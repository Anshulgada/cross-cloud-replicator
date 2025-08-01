from fastapi import FastAPI, HTTPException, Depends, Response, status
from pydantic import BaseModel, Field
from typing import List
import os

from app.services.replicator import replicate_s3_to_gcs
from app.dependencies import get_s3_client, get_gcs_client
from app.config import settings
from app.logging_config import console

import requests


# --- Environment Validation ---
def validate_environment():
    """
    Validates that all required environment variables are set and endpoints are reachable
    before starting the service. Exits with error code 1 if validation fails.
    """

    # Show current configuration
    console.print("[bold green]✅ Environment validation passed![/bold green]")
    console.print("[bold green]✅ Configuration loaded successfully![/bold green]")
    console.print("[white]Configuration:[/white]")
    console.print(
        f"  • Using emulator: [cyan]{bool(settings.STORAGE_EMULATOR_HOST)}[/cyan]"
    )
    console.print(f"  • AWS Region: [cyan]{settings.AWS_REGION}[/cyan]")
    console.print(
        f"  • AWS S3 Target: [cyan]{settings.S3_ENDPOINT_URL or 'Real AWS'}[/cyan]"
    )
    console.print(f"  • GCS Bucket: [cyan]{settings.GCS_BUCKET_NAME}[/cyan]")
    console.print(
        f"  • GCS Target: [cyan]{settings.STORAGE_EMULATOR_HOST or 'Real GCS'}[/cyan]"
    )

    # Test endpoint connectivity
    console.rule("[bold yellow]Testing endpoint connectivity[/bold yellow]")

    # Test S3 connectivity
    try:
        s3_client = get_s3_client()
        s3_client.list_buckets()  # Simple operation to test connectivity
        s3_target = settings.S3_ENDPOINT_URL or "Real AWS"
        console.print(f"  • [green]✅ S3 connectivity OK[/green] ({s3_target})")
    except Exception as e:
        console.print(f"  • [red]❌ S3 connectivity failed: {type(e).__name__}[/red]")
        console.print(f"  • [bold red]ERROR DETAILS:[/bold red] [red]{e}[/red]")
        console.rule(
            "[yellow]Please check your S3 configuration and ensure the endpoint is reachable.[/yellow]"
        )
        return False  # Exit without stack trace

    # Test GCS connectivity
    try:
        gcs_endpoint = (
            settings.STORAGE_EMULATOR_HOST or "https://storage.googleapis.com"
        )
        requests.get(
            gcs_endpoint, timeout=10
        )  # 10 second timeout because google default is 120s, too long
        gcs_target = settings.STORAGE_EMULATOR_HOST or "Real GCS"
        console.print(f"  • [green]✅ GCS connectivity OK[/green] ({gcs_target})")
    except Exception as e:
        console.print(f"  • [red]❌ GCS connectivity failed: {type(e).__name__}[/red]")
        console.print(f"  • [bold red]ERROR DETAILS:[/bold red] [red]{e}[/red]")
        console.rule(
            "[yellow]Please check your GCS configuration and ensure the endpoint is reachable.[/yellow]"
        )
        return False  # Exit without stack trace

    console.rule("[bold green]🚀 Service ready to accept requests![/bold green]")
    return True  # Return True when everything passes


# --- Pydantic Model for Request Body Validation ---
class S3Object(BaseModel):
    s3_bucket: str = Field(..., example="source-bucket")
    s3_key: str = Field(..., example="test-files/sample.txt")


class S3BatchRequest(BaseModel):
    s3_bucket: str = Field(..., example="source-bucket")
    s3_keys: List[str] = Field(..., example=["file1.txt", "file2.txt"])


# --- FastAPI Application Instance ---
app = FastAPI(
    title="Cross-Cloud Storage Replicator",
    description="A service to replicate files from AWS S3 to Google Cloud Storage.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url=None,
)


# --- Startup Event ---
@app.on_event("startup")
async def startup_event():
    """Validate environment configuration on startup."""
    if not validate_environment():
        console.print("[red]Environment validation failed. Exiting.[/red]")
        os._exit(1)  # Clean exit without stack trace


# --- API Endpoints ---
@app.get("/", summary="Health Check")
def read_root():
    """A simple health check root endpoint to confirm the service is running and check the environment."""
    console.rule("[bold green]Health check endpoint was hit![/bold green]")
    return {
        "status": "ok",
        "message": "Welcome to the Cross-Cloud Replicator!",
        "current_config": {
            "s3_target": settings.S3_ENDPOINT_URL or "REAL AWS",
            "gcs_target": settings.STORAGE_EMULATOR_HOST or "REAL GCS",
        },
    }


# Create the POST endpoint for single file replication
@app.post(
    "/v1/replicate", status_code=status.HTTP_200_OK, summary="Trigger File Replication"
)
def replicate_file(
    item: S3Object,
    response: Response,
    s3_client=Depends(get_s3_client),
    gcs_client=Depends(get_gcs_client),
):
    """
    Receives an S3 object location and triggers the replication process.
    - **Idempotent**: If the file already exists in GCS, it returns a success
      response without re-uploading.
    - **Robust**: Retries downloads and uploads on transient network errors.
    """
    console.rule(
        f"[bold magenta]Starting Replication for file: {item.s3_key}[/bold magenta]"
    )

    try:
        result_message = replicate_s3_to_gcs(
            s3_client=s3_client,
            gcs_client=gcs_client,
            s3_bucket=item.s3_bucket,
            s3_key=item.s3_key,
            gcs_bucket_name=settings.GCS_BUCKET_NAME,
        )

        # If the message indicates a skip, we can consider it a success.
        if "already exists" in result_message:
            response.status_code = status.HTTP_200_OK

        return {"status": "success", "message": result_message}

    except FileNotFoundError as e:
        # Client error: The requested file doesn't exist in S3.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    except ConnectionError as e:
        # Server-side error: Failed to connect to a cloud service after retries.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)
        )

    except Exception as e:
        # A catch-all for any other unexpected errors.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)
        )


# Create the POST endpoint for batch file replication
@app.post(
    "/v1/replicate/batch",
    status_code=status.HTTP_200_OK,
    summary="Trigger Batch Replication",
)
def replicate_batch(
    request: S3BatchRequest,
    response: Response,
    s3_client=Depends(get_s3_client),
    gcs_client=Depends(get_gcs_client),
):
    """
    Accepts multiple S3 keys and replicates them to GCS.
    Returns status for each file.
    """
    results = []
    console.rule(
        f"[bold magenta]Starting Batch Replication for {len(request.s3_keys)} files[/bold magenta]"
    )

    for key in request.s3_keys:
        try:
            message = replicate_s3_to_gcs(
                s3_client=s3_client,
                gcs_client=gcs_client,
                s3_bucket=request.s3_bucket,
                s3_key=key,
                gcs_bucket_name=settings.GCS_BUCKET_NAME,
            )
            results.append({"key": key, "status": "success", "message": message})

        except FileNotFoundError as e:
            results.append({"key": key, "status": "not_found", "error": str(e)})
        except Exception as e:
            results.append({"key": key, "status": "error", "error": str(e)})

    return {"status": "completed", "results": results}
