from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import ValidationError, model_validator
from rich.console import Console
import os

console = Console()


class Settings(BaseSettings):
    """
    Loads and validates application settings from environment variables.
    It checks .env.local first, then .env, allowing for easy local overrides.
    """

    model_config = SettingsConfigDict(
        env_file=(".env.local", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # STRICT - these are required for app to function
    AWS_ACCESS_KEY_ID: str
    AWS_SECRET_ACCESS_KEY: str
    AWS_REGION: str
    GCS_BUCKET_NAME: str

    # This is only required for real GCS, so it can be optional.
    GOOGLE_APPLICATION_CREDENTIALS: str | None = None

    # --- Local Emulator Overrides (Optional) ---
    S3_ENDPOINT_URL: str | None = None
    STORAGE_EMULATOR_HOST: str | None = None

    @model_validator(mode="after")
    def validate_conditional_requirements(self):
        """Handle complex business rules"""

        if not self.STORAGE_EMULATOR_HOST and not self.GOOGLE_APPLICATION_CREDENTIALS:
            raise ValueError(
                "GOOGLE_APPLICATION_CREDENTIALS required when not using emulator"
            )
        return self


def create_settings() -> Settings:
    """Factory function with nice error handling"""
    console.rule("[bold yellow]Validating Configuration[/bold yellow]")

    try:
        settings = Settings()
        return settings

    except ValidationError as e:
        console.print("[bold red]❌ Missing required environment variables:[/bold red]")

        # Parse Pydantic errors for nice display
        missing_vars = []
        for error in e.errors():
            if error["type"] == "missing":
                var = error["loc"][0]
                missing_vars.append(var)

        for var in missing_vars:
            console.print(f"  • [red]{var}[/red]")

        console.print("[yellow]Please set these variables and restart.[/yellow]")
        os._exit(1)  # Clean exit, no stack trace

    except Exception as e:
        console.print(f"[red]❌ Configuration failed: {e}[/red]")
        console.print("[yellow]Please check your environment variables.[/yellow]")
        os._exit(1)  # Clean exit, no stack trace


# Use it
settings = create_settings()
