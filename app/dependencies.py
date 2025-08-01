import boto3
from google.cloud import storage
from functools import lru_cache
from app.config import settings
from google.auth.credentials import AnonymousCredentials
from app.logging_config import console


@lru_cache(maxsize=1)
def get_s3_client():
    """
    Provides a boto3 S3 client.
    - If S3_ENDPOINT_URL is set in the environment, it connects to a local emulator (like MinIO).
    - Otherwise, it connects to the real AWS S3 service using the provided credentials.
    """
    if settings.S3_ENDPOINT_URL:
        console.log(
            f"Creating S3 client for local endpoint: [cyan]{settings.S3_ENDPOINT_URL}[/cyan]"
        )
        return boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL,
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_REGION,
        )
    else:
        console.log(
            "Creating S3 client for [bold yellow]real AWS environment[/bold yellow]."
        )
        return boto3.client(
            "s3",
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_REGION,
        )


@lru_cache(maxsize=1)
def get_gcs_client():
    """
    Provides a Google Cloud Storage client.
    - If STORAGE_EMULATOR_HOST is set, it connects to a local emulator (like fake-gcs-server).
    - Otherwise, it connects to the real GCS service, using the service account
      JSON file specified by GOOGLE_APPLICATION_CREDENTIALS.
    """
    if settings.STORAGE_EMULATOR_HOST:
        console.log(
            f"Creating GCS client for local emulator: [cyan]{settings.STORAGE_EMULATOR_HOST}[/cyan]"
        )
        return storage.Client(
            credentials=AnonymousCredentials(),
            project="local-dev",
            client_options={"api_endpoint": settings.STORAGE_EMULATOR_HOST},
        )
    else:
        console.log(
            "Creating GCS client for [bold yellow]real Google Cloud environment[/bold yellow]."
        )
        return storage.Client()
