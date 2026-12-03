import re
import time
import requests
from playwright.sync_api import sync_playwright

WEB_APP_URL = "https://script.google.com/macros/s/AKfycbz2OmKRwwTTsN5M47nMZTZeHynlm-MXMcs1aSxRYcVZiWJvrk5029ECd2RlFzexe91TzQ/exec"
START_URL = "https://vcourts.gov.in/virtualcourt/"


def fetch_pending_vehicles():
    res = requests.get(f"{WEB_APP_URL}?action=getData", timeout=30)
    res.raise_for_status()
    data = res.json()
    return [item["vehicleNo"].strip().upper() for item in data.get("pending", []) if item.get("vehicleNo")]


def send_check_result(payload):
    try:
        requests.post(WEB_APP_URL, json=payload, timeout=30)
    except Exception as e:
        print("Apps Script update error:", e)


def open_up_challan_tab(page):
    page.goto(START_URL, wait_until="domcontentloaded")

    select_loc = page.locator("select").first
    select_loc.wait_for(state="visible", timeout=20000)

    option_value = select_loc.evaluate("""(sel) => {
        for (const opt of sel.options) {
            const txt = (opt.textContent || "").toLowerCase();
            if (txt.includes("uttar pradesh") && txt.includes("traffic")) {
                return opt.value;
            }
        }
        return null;
    }""")

    if option_value:
        select_loc.select_option(option_value)
    else:
        select_loc.select_option(label="Uttar Pradesh(Traffic Department)")

    proceed_btn = page.locator("button, input[type='submit'], input[type='button'], a").filter(
        has_text=re.compile(r"proceed|continue|submit|go", re.I)
    ).first
    if proceed_btn.count() > 0:
        proceed_btn.click()
    else:
        page.locator("button[type='submit'], input[type='submit']").first.click()

    challan_tab = page.get_by_text(re.compile(r"challan\s*/?\s*vehicle\s*no", re.I)).first
    challan_tab.wait_for(state="visible", timeout=20000)
    challan_tab.click()


def parse_case_details_page(page):
    kv = page.evaluate("""() => {
        const map = {};
        document.querySelectorAll("table tr").forEach(tr => {
            const cells = Array.from(tr.querySelectorAll("th, td")).map(c => (c.innerText || "").trim());
            if (cells.length >= 2) {
                map[cells[0].replace(/:$/, "").trim()] = cells[1].trim();
            }
        });
        return map;
    }""")

    body_text = page.inner_text("body")
    fine_match = re.search(r"Proposed\s*Fine\s*[:\-]?\s*([0-9,.]+)", body_text, re.I)
    fine_val = fine_match.group(1) if fine_match else ""

    allocated_date = (kv.get("Allocated Date") or "").strip()
    has_alloc = bool(allocated_date and allocated_date not in ["-", "NA", "N/A"])

    details = {
        "allocatedDate": allocated_date,
        "challanNo": kv.get("Challan No.") or kv.get("Challan No") or "",
        "caseNo": kv.get("Registration No.") or kv.get("Case No") or "",
        "cnr": kv.get("CNR") or "",
        "partyName": kv.get("Name") or "",
        "placeOfOffence": kv.get("Place of Offence") or "",
        "districtName": kv.get("District Name") or "",
        "receivedDate": kv.get("Received Date") or "",
        "verifiedDate": kv.get("Verified Date") or "",
        "dateOfProceeding": kv.get("Date of Proceeding") or "",
        "fine": fine_val
    }

    return has_alloc, details


def main():
    vehicles = fetch_pending_vehicles()
    if not vehicles:
        print("Pending list mein koi vehicle nahi mila.")
        return

    print(f"Total Pending Vehicles: {len(vehicles)}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()

        for idx, v_no in enumerate(vehicles, start=1):
            print(f"\n[{idx}/{len(vehicles)}] Checking Vehicle: {v_no}")
            open_up_challan_tab(page)

            veh_input = page.locator("input[placeholder*='Vehicle' i], input[name*='veh' i], input[id*='veh' i]").first
            veh_input.wait_for(state="visible", timeout=15000)
            veh_input.fill(v_no)

            cap_input = page.locator("input[placeholder*='Captcha' i], input[name*='cap' i], input[id*='cap' i]").first
            if cap_input.count() > 0:
                cap_input.click()

            print("-> Vehicle Number bhar diya gaya hai. Screen par Captcha type karke Submit dabayein...")

            page.wait_for_function(
                """() => {
                    const txt = document.body.innerText || "";
                    return txt.includes("No. of Records") ||
                           txt.toLowerCase().includes("no record") ||
                           txt.toLowerCase().includes("record not found") ||
                           txt.includes("Virtual Court Case Details");
                }""",
                timeout=180000
            )
            time.sleep(1)

            body_now = page.inner_text("body")
            if re.search(r"no\s*record|record\s*not\s*found", body_now, re.I):
                print("-> Koi record nahi mila.")
                send_check_result({
                    "vehicleNo": v_no,
                    "hasAllocatedDate": False,
                    "remarks": "No record found on portal"
                })
                continue

            view_links = page.locator("table a, table button").filter(has_text=re.compile(r"^View$", re.I))
            total_views = view_links.count()
            print(f"-> Total records/View links found: {total_views}")

            found_any_allocated = False

            for v_idx in range(total_views):
                current_views = page.locator("table a, table button").filter(has_text=re.compile(r"^View$", re.I))
                current_views.nth(v_idx).click()
                page.wait_for_selector("text=Allocated Date", timeout=15000)
                time.sleep(0.5)

                has_alloc, details = parse_case_details_page(page)
                print(f"   Record {v_idx + 1}: Allocated Date = '{details['allocatedDate'] or 'Not Yet'}'")

                if has_alloc:
                    found_any_allocated = True
                    send_check_result({
                        "vehicleNo": v_no,
                        "hasAllocatedDate": True,
                        "details": details,
                        "remarks": f"Allocated on {details['allocatedDate']}"
                    })

                back_btn = page.locator("button, input[type='button'], input[type='submit'], a").filter(
                    has_text=re.compile(r"^Back$", re.I)
                ).first
                if back_btn.count() > 0:
                    back_btn.click()
                    page.wait_for_selector("text=No. of Records", timeout=15000)

            if not found_any_allocated:
                send_check_result({
                    "vehicleNo": v_no,
                    "hasAllocatedDate": False,
                    "remarks": "Checked; Allocated Date not available yet"
                })

        print("\nSabhi pending vehicles check ho gaye hain. Web UI refresh karke dekhein.")
        input("Browser band karne ke liye Enter dabayein...")
        browser.close()


if __name__ == "__main__":
    main()
