import requests
import logging

from .config import settings

log = logging.getLogger(__name__)


class KommoClient:
    def __init__(self):
        self.domain = settings.kommo_domain
        self.base_url = f"https://{self.domain}.kommo.com"
        self.access_token = settings.kommo_access_token

    @property
    def _headers(self):
        return {"Authorization": f"Bearer {self.access_token}"}

    def _request(self, method, path, **kwargs):
        resp = requests.request(method, f"{self.base_url}{path}", headers=self._headers, **kwargs)
        resp.raise_for_status()
        return resp.json() if resp.content else None

    def get_lead(self, lead_id):
        return self._request("GET", f"/api/v4/leads/{lead_id}", params={"with": "contacts"})

    def get_contact(self, contact_id):
        return self._request("GET", f"/api/v4/contacts/{contact_id}")

    def add_note(self, lead_id, text):
        return self._request("POST", f"/api/v4/leads/{lead_id}/notes", json=[{
            "note_type": "common",
            "params": {"text": text},
        }])

    @staticmethod
    def extract_contact_fields(contact):
        """Extract name, email, phone, nif from a Kommo contact."""
        name = contact.get("name", "")
        email, phone, nif = None, None, None
        for field in contact.get("custom_fields_values") or []:
            code = field.get("field_code", "")
            field_name = field.get("field_name", "")
            values = field.get("values")
            if not values:
                continue
            val = values[0].get("value")
            if code == "EMAIL":
                email = val
            elif code == "PHONE":
                phone = val
            elif field_name == "NIF":
                nif = val
        return name, email, phone, nif

    @staticmethod
    def extract_lead_services(lead):
        """Extract service names from Administrativo/Juridico custom fields."""
        services = []
        for field in lead.get("custom_fields_values") or []:
            if field.get("field_name") in ("Administrativo", "Juridico"):
                for v in field.get("values") or []:
                    name = v.get("value")
                    if name:
                        services.append(name)
        return services


kommo = KommoClient()
