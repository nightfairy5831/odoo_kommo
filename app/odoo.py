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

    def find_or_create_partner(self, name, email=None, phone=None, nif=None):
        ids = self.execute("res.partner", "search", [("name", "=", name)])
        if ids:
            partner_id = ids[0]
            # Update NIF if missing
            if nif:
                existing = self.execute("res.partner", "read", [partner_id], fields=["vat"])
                if existing and not existing[0].get("vat"):
                    self.execute("res.partner", "write", [partner_id], {"vat": nif})
            return partner_id
        vals = {"name": name, "customer_rank": 1}
        if email:
            vals["email"] = email
        if phone:
            vals["phone"] = phone
        if nif:
            vals["vat"] = nif
        return self.execute("res.partner", "create", vals)

    def find_product_by_name(self, raw_name):
        """Smart product search. Handles Kommo formats:
        - 'Category - Service'           e.g. 'AIMA - Upload Documentos'
        - 'Category - Service - Extra'   e.g. 'AIMA - Renovação A.R - pós 30/06/2025'
        - 'SubCat - Detail'              e.g. 'Ação Judicial - CPLP' (full name is product)
        - 'Service' (no category)        e.g. 'Acompanhamento'
        """
        # 1. Exact match on full name
        ids = self.execute("product.product", "search", [("name", "=", raw_name)])
        if ids:
            return ids[0]

        # 2. Parse 'Category - Service[ - Extra]'
        parts = [p.strip() for p in raw_name.split(" - ")]
        if len(parts) < 2:
            return None

        category_hint = parts[0]

        # 3. Try full name as composite product name (e.g. 'Ação Judicial - CPLP')
        #    Already tried above in step 1

        # 4. Try progressively shorter service names (remove segments from right)
        for end in range(len(parts), 1, -1):
            candidate = " - ".join(parts[1:end])

            # Exact match
            ids = self.execute("product.product", "search", [("name", "=", candidate)])
            if len(ids) == 1:
                return ids[0]
            if len(ids) > 1:
                narrowed = self._filter_by_category(ids, category_hint)
                return narrowed[0] if narrowed else ids[0]

            # Prefix match (handles Odoo names with trailing *, e.g. 'Cessação*')
            ids = self.execute("product.product", "search",
                [("name", "=like", candidate + "%")])
            if len(ids) == 1:
                return ids[0]
            if len(ids) > 1:
                narrowed = self._filter_by_category(ids, category_hint)
                return narrowed[0] if narrowed else ids[0]

        # 5. Try composite: 'Category - Service' as full product name
        #    e.g. Kommo sends 'Empresa - Constituição' → Odoo has 'Empresa - Constituição'
        composite = f"{category_hint} - {parts[1]}"
        ids = self.execute("product.product", "search", [("name", "=like", composite + "%")])
        if ids:
            return ids[0]

        # 6. Fallback: search all words in any order (handles reversed names)
        service_part = " - ".join(parts[1:])
        words = [w for w in service_part.split() if len(w) > 2]
        if words:
            domain = [("name", "ilike", w) for w in words]
            ids = self.execute("product.product", "search", domain)
            if len(ids) == 1:
                return ids[0]
            if len(ids) > 1:
                narrowed = self._filter_by_category(ids, category_hint)
                return narrowed[0] if narrowed else ids[0]

        return None

    def _filter_by_category(self, product_ids, category_hint):
        """Filter products by Odoo category using Kommo category hint."""
        categ_map = {
            "A.T Finanças": "A.T - Finanças",
            "Docs Brasil": "Docs. Brasil",
            "Seguranca Social": "Segurança Social",
        }
        odoo_categ = categ_map.get(category_hint, category_hint)
        categ_ids = self.execute("product.category", "search",
            [("name", "ilike", odoo_categ)])
        if not categ_ids:
            return product_ids
        return self.execute("product.product", "search",
            [("id", "in", product_ids), ("categ_id", "in", categ_ids)])

    def get_default_sale_tax_id(self):
        """Get company default sales tax ID (e.g. IVA 23%)."""
        company = self.execute("res.company", "search_read", [],
            fields=["account_sale_tax_id"], limit=1)
        if company and company[0].get("account_sale_tax_id"):
            return company[0]["account_sale_tax_id"][0]
        return None

    def get_default_service_account_id(self):
        """Get default service income account (721000)."""
        ids = self.execute("account.account", "search",
            [("code", "=", "721000")])
        return ids[0] if ids else None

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
