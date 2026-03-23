from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Odoo
    odoo_url: str
    odoo_db: str
    odoo_user: str
    odoo_password: str

    # Kommo
    kommo_domain: str
    kommo_access_token: str  # long-lived token from private integration
    kommo_won_status_id: int = 142  # find via /api/v4/leads/pipelines
    kommo_pipeline_ids: str = ""  # comma-separated pipeline IDs that trigger invoices

    # Deployment
    backend_url: str = ""

    model_config = {"env_file": ".env"}


settings = Settings()
