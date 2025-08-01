from tenacity import retry, stop_after_attempt, wait_exponential, RetryError
from botocore.exceptions import ClientError as BotoClientError
from google.api_core.exceptions import GoogleAPICallError, NotFound
import time

from app.logging_config import console


def replicate_s3_to_gcs(
    s3_client, gcs_client, s3_bucket: str, s3_key: str, gcs_bucket_name: str
):
    """
    Performs fast, memory-efficient file replication from S3 to GCS.
    Uses streaming without buffering or seek operations.

    Args:
        s3_client: An initialized Boto3 S3 client.
        gcs_client: An initialized Google Cloud Storage client.
        s3_bucket: The source S3 bucket name.
        s3_key: The key (path) of the object in the S3 bucket.
        gcs_bucket_name: The destination GCS bucket name.

    Returns:
        A string describing the result of the operation.
    """
    console.rule(
        f"[bold blue]REPLICATING: [white]s3://{s3_bucket}/{s3_key} -> gs://{gcs_bucket_name}/{s3_key}[/white][/bold blue]"
    )

    # Diagnostic check - Exit early if we can't connect to the endpoint
    try:
        file_info = get_file_info(s3_client, s3_bucket, s3_key)
        console.log(f"[white]File info: {file_info}[/white]")
    except Exception as e:
        # Other unexpected errors during diagnostic check
        error_msg = f"Could not get file info - {e}"
        console.print(f"[bold red]FATAL ERROR:[/bold red] [red]{error_msg}[/red]")
        raise

    # Prepare GCS bucket and blob references with better error handling
    try:
        gcs_bucket = gcs_client.get_bucket(gcs_bucket_name, timeout=10)
        console.log(f"[white]Found GCS bucket: {gcs_bucket_name}[/white]")
    except NotFound:
        console.log(
            f"[white]GCS bucket '{gcs_bucket_name}' not found. Creating it...[/white]"
        )
        gcs_bucket = gcs_client.create_bucket(gcs_bucket_name)

    blob = gcs_bucket.blob(s3_key)

    # Idempotency Check
    console.log("[white]Checking for existing file in GCS...[/white]")
    try:
        if blob.exists():
            msg = f"Object '{s3_key}' already exists in GCS. No action taken."
            console.rule(f"[yellow]IDEMPOTENCY:[/yellow] [green]{msg}[/green]")
            return msg
    except Exception as e:
        error_msg = f"Error checking GCS file existence: {type(e).__name__}: {e}"
        console.print(f"[bold red]FATAL ERROR:[/bold red] [red]{error_msg}[/red]")
        raise

    # Memory-efficient streaming replication with retry
    @retry(
        stop=stop_after_attempt(3),  # Maximum 3 attempts
        wait=wait_exponential(multiplier=1, min=1, max=5),  # Exponential backoff
        before_sleep=lambda retry_state: console.log(
            f"[yellow]Retrying in {retry_state.next_action.sleep:.2f}s... (Attempt {retry_state.attempt_number})[/yellow]"
        ),
    )
    def replicate_with_retry():
        attempt_start = time.time()
        console.log("[white]Attempting to replicate...[/white]")
        try:
            # Download from S3 - get fresh stream each time
            console.log("[white]Getting fresh S3 stream...[/white]")
            download_start = time.time()
            console.log("[white]Downloading from S3...[/white]")

            s3_response = s3_client.get_object(Bucket=s3_bucket, Key=s3_key)
            s3_stream = s3_response["Body"]
            content_length = s3_response.get("ContentLength", 0)
            content_type = s3_response.get("ContentType", "application/octet-stream")

            download_time = time.time() - download_start
            console.log(
                f"[bold green]Got S3 stream in {download_time:.2f}s (size: {content_length} bytes, content-type: {content_type})[/bold green]"
            )

            # Upload to GCS
            console.log(
                f"[white]Uploading to GCS (size: {content_length / 1024:.2f} KB)...[/white]"
            )
            upload_start = time.time()

            # Smart timeout based on file size (minimum 20s, +1s per MB)
            file_size_mb = content_length / (1024 * 1024) if content_length > 0 else 1
            timeout = max(20, int(20 + file_size_mb))

            # Force simple upload instead of resumable for emulator compatibility
            blob.upload_from_file(
                s3_stream,
                timeout=timeout,  # Timeout based on file size
                content_type=content_type,
                size=content_length if content_length > 0 else None,
                checksum=None,  # Skip checksum for speed
            )

            upload_time = time.time() - upload_start
            global total_time
            total_time = time.time() - attempt_start

            console.log(
                f"[bold green]GCS upload completed in {upload_time:.2f}s[/bold green]"
            )
            console.rule(
                f"[bold green]Total replication time: {total_time:.2f}s[/bold green]"
            )

        except BotoClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            if error_code == "NoSuchKey":
                raise FileNotFoundError(
                    f"Object '{s3_key}' not found in S3 bucket '{s3_bucket}'."
                )
            raise ConnectionError(f"S3 API Error ({error_code}): {e}")

        except GoogleAPICallError as e:
            raise ConnectionError(f"GCS API Error: {e}")
        except Exception as e:
            raise ConnectionError(
                f"Unexpected error during replication: {type(e).__name__}: {e}"
            )

    try:
        replicate_with_retry()

        success_msg = f"Successfully replicated '{s3_key}' to GCS in {total_time:.2f}s"
        console.print(f"[bold green]SUCCESS:[/bold green] {success_msg}")
        return success_msg

    except (RetryError, FileNotFoundError, ConnectionError) as e:
        console.print(f"[bold red]REPLICATION FAILED:[/bold red] {e}")
        raise

    except Exception as e:
        error_msg = f"Unexpected error: {type(e).__name__}: {e}"
        console.log(f"[bold red]REPLICATION FAILED:[/bold red] {error_msg}")
        raise ConnectionError(error_msg)


def get_file_info(s3_client, s3_bucket: str, s3_key: str):
    """
    Helper function to get file information before replication.
    """
    try:
        response = s3_client.head_object(Bucket=s3_bucket, Key=s3_key)
        return {
            "size": response.get("ContentLength", 0),
            "last_modified": response.get("LastModified"),
            "content_type": response.get("ContentType", "unknown"),
            "etag": response.get("ETag", "").strip('"'),
        }
    except BotoClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise FileNotFoundError(
                f"File '{s3_key}' not found in bucket '{s3_bucket}'"
            )
        raise ConnectionError(
            f"Could not connect to S3 to get file info: {type(e).__name__}: {e}"
        )
