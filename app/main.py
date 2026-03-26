import logging
from collections import deque
from datetime import datetime, timezone

from fastapi import FastAPI, Form, Request, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse

from .config import settings
from .odoo import odoo
from .kommo import kommo

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

KOMMO_WON_STATUS = settings.kommo_won_status_id
ALLOWED_PIPELINES = {int(x) for x in settings.kommo_pipeline_ids.split(",") if x.strip()} if settings.kommo_pipeline_ids else set()

# In-memory event log for dashboard
events = deque(maxlen=100)

app = FastAPI(title="Kommo-Odoo Bridge")


def log_event(etype, message, lead_id=None, error=False):
    events.appendleft({
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "type": etype,
        "lead_id": lead_id,
        "message": message,
        "error": error,
    })


# --- Core logic ---

def process_won_deal(lead_id: int):
    """Full pipeline: Kommo deal -> Odoo invoice -> Kommo note."""
    try:
        ref = f"KOMMO-{lead_id}"

        # Idempotency: skip if invoice already exists
        if odoo.find_invoice_by_ref(ref):
            log_event("skip", "Invoice already exists", lead_id)
            return

        # 1. Get lead + primary contact from Kommo
        lead = kommo.get_lead(lead_id)
        contacts = (lead.get("_embedded") or {}).get("contacts", [])
        if not contacts:
            raise ValueError("Lead has no linked contacts")

        contact = kommo.get_contact(contacts[0]["id"])
        name, email, phone, nif = kommo.extract_contact_fields(contact)
        if not name:
            name = f"Contact {contacts[0]['id']}"

        # 2. Create/find partner in Odoo (with NIF)
        partner_id = odoo.find_or_create_partner(name, email=email, phone=phone, nif=nif)

        # 3. Create invoice lines from Kommo services
        services = kommo.extract_lead_services(lead)
        price = lead.get("price") or 0
        default_tax_id = odoo.get_default_sale_tax_id()
        default_account_id = odoo.get_default_service_account_id()

        if services:
            lines = []
            for svc in services:
                product_id = odoo.find_product_by_name(svc)
                line = {"name": svc, "quantity": 1}
                if product_id:
                    line["product_id"] = product_id
                else:
                    line["price_unit"] = price / len(services)
                    if default_tax_id:
                        line["tax_ids"] = [(6, 0, [default_tax_id])]
                    if default_account_id:
                        line["account_id"] = default_account_id
                lines.append(line)
        else:
            line = {"name": lead.get("name", "Service"), "quantity": 1, "price_unit": price}
            if default_tax_id:
                line["tax_ids"] = [(6, 0, [default_tax_id])]
            if default_account_id:
                line["account_id"] = default_account_id
            lines = [line]

        invoice_id = odoo.create_invoice(partner_id, lines, ref=ref)
        invoice = odoo.get_invoice(invoice_id)

        # 4. Post note back to Kommo
        inv_url = odoo.get_invoice_portal_url(invoice_id)
        currency = invoice["currency_id"][1] if invoice.get("currency_id") else "EUR"
        note_text = (
            f"Fatura criada no Odoo\n"
            f"Numero: {invoice['name']}\n"
            f"Valor: {invoice['amount_total']:.2f} {currency}\n"
            f"Link: {inv_url}"
        )
        kommo.add_note(lead_id, note_text)

        log_event("invoice", f"{invoice['name']} | {invoice['amount_total']:.2f} {currency}", lead_id)
        log.info(f"Lead {lead_id} -> Invoice {invoice['name']}")

    except Exception as e:
        log_event("error", str(e), lead_id, error=True)
        log.exception(f"Failed to process lead {lead_id}")


def process_mock_deal(name: str, email: str, amount: float, service: str):
    """Test pipeline: skip Kommo, create partner + invoice in Odoo only."""
    try:
        ref = f"TEST-{int(datetime.now(timezone.utc).timestamp())}"

        partner_id = odoo.find_or_create_partner(name, email=email or None)

        lines = [{"name": service or "Service", "quantity": 1, "price_unit": amount}]
        invoice_id = odoo.create_invoice(partner_id, lines, ref=ref)
        invoice = odoo.get_invoice(invoice_id)

        currency = invoice["currency_id"][1] if invoice.get("currency_id") else "EUR"
        log_event("test", f"{invoice['name']} | {invoice['amount_total']:.2f} {currency}")
        log.info(f"Mock test -> Invoice {invoice['name']}")

    except Exception as e:
        log_event("error", f"Mock test: {e}", error=True)
        log.exception("Mock test failed")


# --- Routes ---

@app.post("/webhooks/kommo/deal-won")
async def webhook_deal_won(request: Request, bg: BackgroundTasks):
    """Receive Kommo webhook when a deal status changes."""
    form = await request.form()
    queued = []
    i = 0
    while True:
        lid = form.get(f"leads[status][{i}][id]")
        if lid is None:
            break
        status_id = form.get(f"leads[status][{i}][status_id]")
        pipeline_id = form.get(f"leads[status][{i}][pipeline_id]")
        if str(status_id) == str(KOMMO_WON_STATUS):
            if ALLOWED_PIPELINES and pipeline_id and int(pipeline_id) not in ALLOWED_PIPELINES:
                log_event("skip", f"Pipeline {pipeline_id} not in allowed list", int(lid))
                i += 1
                continue
            bg.add_task(process_won_deal, int(lid))
            queued.append(int(lid))
            log_event("webhook", "Deal won received", int(lid))
        i += 1
    return {"status": "ok", "queued": queued}


@app.post("/test/simulate")
async def test_simulate(
    bg: BackgroundTasks,
    mode: str = Form(...),
    lead_id: int = Form(None),
    name: str = Form(None),
    email: str = Form(None),
    amount: float = Form(None),
    service: str = Form(None),
):
    if mode == "real" and lead_id:
        bg.add_task(process_won_deal, lead_id)
        log_event("test", "Real webhook test triggered", lead_id)
    elif mode == "mock" and name and amount is not None:
        bg.add_task(process_mock_deal, name, email or "", amount, service or "Service")
        log_event("test", f"Mock test: {name} | {amount:.2f}")
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "kommo-odoo-bridge"}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    rows = ""
    for e in events:
        cls = "error" if e["error"] else ""
        rows += (
            f"<tr class='{cls}'>"
            f"<td>{e['time']}</td>"
            f"<td>{e['type']}</td>"
            f"<td>{e['lead_id'] or '-'}</td>"
            f"<td>{e['message']}</td>"
            f"</tr>\n"
        )
    return f"""<!DOCTYPE html>
<html><head>
<title>Kommo-Odoo Bridge</title>
<style>
  body {{ font-family: system-ui; margin: 2rem; background: #f5f5f5; }}
  h1 {{ color: #714B67; }}
  table {{ border-collapse: collapse; width: 100%; background: white; border-radius: 8px; overflow: hidden; }}
  th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #eee; font-size: 14px; }}
  th {{ background: #714B67; color: white; }}
  .error {{ background: #fee; color: #c00; }}
  p {{ color: #666; }}
  .test-section {{ display: flex; gap: 1.5rem; margin-bottom: 2rem; }}
  .test-card {{ background: white; border-radius: 8px; padding: 1.2rem; flex: 1; }}
  .test-card h3 {{ margin: 0 0 1rem; color: #714B67; font-size: 15px; }}
  .test-card input {{ width: 100%; padding: 7px 10px; margin-bottom: 8px; border: 1px solid #ddd; border-radius: 4px; box-sizing: border-box; font-size: 13px; }}
  .test-card button {{ background: #714B67; color: white; border: none; padding: 9px 20px; border-radius: 4px; cursor: pointer; font-size: 13px; width: 100%; }}
  .test-card button:hover {{ background: #5a3a52; }}
  .tag {{ display: inline-block; padding: 2px 8px; border-radius: 3px; font-size: 12px; font-weight: 600; }}
  .tag-real {{ background: #e8f5e9; color: #2e7d32; }}
  .tag-mock {{ background: #fff3e0; color: #e65100; }}
</style>
</head><body>
<h1>Kommo &rarr; Odoo Bridge</h1>

<div class="test-section">
  <div class="test-card">
    <h3><span class="tag tag-real">REAL</span> Test with Kommo Lead ID</h3>
    <form method="post" action="/test/simulate">
      <input type="hidden" name="mode" value="real">
      <input type="number" name="lead_id" placeholder="Kommo Lead ID" required>
      <button type="submit">Test Full Pipeline</button>
    </form>
    <p style="font-size:12px;color:#999;margin:8px 0 0;">Fetches lead from Kommo &rarr; creates invoice in Odoo &rarr; posts note back</p>
  </div>
  <div class="test-card">
    <h3><span class="tag tag-mock">MOCK</span> Test with Custom Data</h3>
    <form method="post" action="/test/simulate">
      <input type="hidden" name="mode" value="mock">
      <input type="text" name="name" placeholder="Customer name" required>
      <input type="email" name="email" placeholder="Email (optional)">
      <input type="number" name="amount" placeholder="Amount (e.g. 150.00)" step="0.01" required>
      <input type="text" name="service" placeholder="Service description (optional)">
      <button type="submit">Test Odoo Invoice</button>
    </form>
    <p style="font-size:12px;color:#999;margin:8px 0 0;">Skips Kommo &rarr; creates partner + invoice directly in Odoo</p>
  </div>
</div>

<p>Events: {len(events)} | {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')}</p>
<table>
  <tr><th>Time</th><th>Type</th><th>Lead</th><th>Message</th></tr>
  {rows or '<tr><td colspan="4">No events yet</td></tr>'}
</table>
</body></html>"""
