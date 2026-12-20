# Automated Order Verification System

**[Try the live browser demo](https://rithikjangid.github.io/automation-lab/orders.html)** · [Portfolio](https://rithikjangid.github.io/) · [Combined deployment source](https://github.com/rithikjangid/automation-lab)

No installation is required for the hosted demo. The browser downloads Python packages on first use. Use fictional sample data only; the hosted SQLite data is not durable across restarts.

A shop charges ₹40 for delivery on a ₹500 order. The order webhook arrives twice. This demo flags the overcharge and keeps a single review record, even when the requests arrive together.

![Latest browser demo](https://raw.githubusercontent.com/rithikjangid/automation-lab/portfolio-previews/captures/orders.jpg)

## Run locally

Use Python 3.12. Open a terminal in the project folder. On Windows with PowerShell, run

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest -v
.venv\Scripts\python.exe -m uvicorn app:app
```

On macOS or Linux, run

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python -m uvicorn app:app
```

Open [the demo](http://127.0.0.1:8000/) or [the API explorer](http://127.0.0.1:8000/docs). The browser form calls FastAPI directly. The optional n8n workflow provides another entry point for integrations.

## One-minute walkthrough

1. Submit the prefilled ₹500 basket with ₹40 delivery. Expect **Review required** and a ₹40 overcharge.
2. Submit again. Expect **Duplicate ignored**. SQLite still has a single row for this ID.
3. Change the fee to ₹0 without changing the ID. Expect **Conflicting order**. The original record is preserved for review.
4. Generate a new ID and submit the corrected amounts. Expect **Verified**.

## API contract

POST [sample.json](sample.json) to `/webhook/orders`. In PowerShell, use

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/webhook/orders -ContentType application/json -InFile sample.json
```

The form displays rupees. The API uses integer paise to avoid floating-point errors. The sample contains 50,000 paise (₹500) and a charge of 4,000 paise (₹40).

| Input | Result |
| --- | --- |
| Paid, below ₹500 | Expected delivery ₹40 |
| Paid, ₹500 or above | Expected delivery ₹0 |
| Cancelled | Expected delivery ₹0 |
| Charged fee differs from expected | HTTP 200, `review` with signed difference in paise |
| Same ID and identical details | HTTP 200, original decision and `duplicate: true` |
| Same ID and changed details | HTTP 409, existing row unchanged |
| Missing fields, negative amounts, unsupported status or extra fields | HTTP 422, no insert |

IDs are case-sensitive. SQLite enforces uniqueness with a primary key. A single insert with conflict handling prevents concurrent retries from both creating records. The test suite includes 12 concurrent deliveries and a restart check.

## Optional n8n integration

Run n8n and FastAPI on the same machine outside containers. Import [order-workflow.json](order-workflow.json) in n8n. Check the **Verify with Python** URL before running. The default assumes FastAPI listens on port 8000.

1. Select **Receive order** and start listening for a test event.
2. Send the sample to the displayed test URL using the PowerShell command above with the URI replaced by the n8n test URL. A typical local URL is `http://localhost:5678/webhook-test/order-check`.
3. Inspect the three nodes. The webhook receives JSON, the HTTP Request node sends the body to Python, and Respond to Webhook returns the API status and JSON to the caller.
4. For repeated calls, publish the workflow on a local instance and use its production URL. Keep the service on a trusted local machine.

Tested locally with n8n 2.50.16 and Python 3.12. Sending the sample twice returned HTTP 200 with duplicate false then true. Changing the fee returned 409. An empty object returned 422.

## Scope

This is a local learning project using sample data and explicit business rules. It checks fees and retries. It never charges or refunds money. Reviews are recorded in SQLite for manual inspection. No external notifications are sent. Use a separate ORDER_DB file for each test environment. Authentication, signed webhooks, rate limits and a retention policy are needed before accepting real orders.

## Practice

Read `verify()` in [app.py](app.py). Predict the result for a ₹499.99 basket with a ₹40 fee, then try ₹500. Find the matching test in [test_orders.py](test_orders.py). Explain why checking for an existing row before inserting would be risky with two simultaneous requests.


## Publishing updates

Edit `app.py` for Python, `index.html` for the page and its hero summary, and `project.js` or `project.css` for interactions and styling. Push to `main`. Automation Lab checks for changes every 30 minutes and refreshes the demo and portfolio after validation. Keep the standalone markers, API paths and demo selectors intact. New dependencies or files require a matching update to the lab importer. Documentation and tests stay in this repository.
