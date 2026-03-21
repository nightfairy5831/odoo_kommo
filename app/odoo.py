import xmlrpc.client
import logging

from .config import settings

log = logging.getLogger(__name__)


class OdooClient:
    def __init__(self):
        self.url = settings.odoo_url
        self.db = settings.odoo_db
        self.user = settings.odoo_user
        self.password = settings.odoo_password
        self._uid = None

    @property
    def uid(self):
        if not self._uid:
            common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common")
            self._uid = common.authenticate(self.db, self.user, self.password, {})
            if not self._uid:
                raise ConnectionError("Odoo authentication failed")
        return self._uid

    def execute(self, model, method, *args, **kwargs):
        models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object")
        return models.execute_kw(
            self.db, self.uid, self.password, model, method, list(args), kwargs or {}
        )

    def find_or_create_partner(self, name, email=None, phone=None):
        ids = self.execute("res.partner", "search", [("name", "=", name)])
        if ids:
            return ids[0]
        vals = {"name": name, "customer_rank": 1}
        if email:
            vals["email"] = email
        if phone:
            vals["phone"] = phone
        return self.execute("res.partner", "create", vals)

    def find_invoice_by_ref(self, ref):
        """Check if invoice already exists (idempotency)."""
        ids = self.execute(
            "account.move", "search",
            [("ref", "=", ref), ("move_type", "=", "out_invoice")],
        )
        return ids[0] if ids else None

    def create_invoice(self, partner_id, lines, ref=None):
        vals = {
            "move_type": "out_invoice",
            "partner_id": partner_id,
            "invoice_line_ids": [(0, 0, line) for line in lines],
        }
        if ref:
            vals["ref"] = ref
        invoice_id = self.execute("account.move", "create", vals)
        self.execute("account.move", "action_post", [invoice_id])
        return invoice_id

    def get_invoice(self, invoice_id):
        records = self.execute(
            "account.move", "read", [invoice_id],
            fields=["name", "amount_total", "state", "currency_id"],
        )
        return records[0] if records else None

    def get_invoice_portal_url(self, invoice_id):
        """Return backend URL for the invoice."""
        return f"{self.url}/web#id={invoice_id}&model=account.move&view_type=form"


odoo = OdooClient()
