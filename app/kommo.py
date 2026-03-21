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
        """Extract name, email, phone from a Kommo contact."""
        name = contact.get("name", "")
        email, phone = None, None
        for field in contact.get("custom_fields_values") or []:
            code = field.get("field_code", "")
            values = field.get("values")
            if not values:
                continue
            val = values[0].get("value")
            if code == "EMAIL":
                email = val
            elif code == "PHONE":
                phone = val
        return name, email, phone


kommo = KommoClient()
