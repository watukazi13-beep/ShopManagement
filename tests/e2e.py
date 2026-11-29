"""End-to-end test: drives the app in a headless browser (device-only mode) and checks the numbers.
Run:  python3 -m http.server 8765  (in the repo folder), then  python3 tests/e2e.py
"""
import json, sys, os
# Let the test intercept requests made by the offline service worker too.
os.environ.setdefault('PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS', '1')
from playwright.sync_api import sync_playwright, expect

URL = os.environ.get('APP_URL', 'http://localhost:8765/')
OUT = os.environ.get('SHOTS', '/tmp/shots/')
os.makedirs(OUT, exist_ok=True)
W, H = (int(x) for x in os.environ.get('VIEW', '390x844').split('x'))
fails = []

def check(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond: fails.append(msg)

def data(pg):
    return pg.evaluate("JSON.parse(localStorage.getItem('shop-local-data-v1')||'{}')")

def item(pg, name):
    return next(i for i in data(pg).get('items', {}).values() if i['name'] == name)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={'width': W, 'height': H})
    COLLECT = os.environ.get('COLLECT')
    seen_text = set()
    if COLLECT:
        # Record every piece of text the app shows (used to check translations cover everything).
        ctx.expose_function('__collect', lambda t: seen_text.add(t))
        ctx.add_init_script("""(() => { const S = new Set(); const send = (t) => { t = (t || '').replace(/\\s+/g, ' ').trim(); if (t && /[A-Za-z]{2}/.test(t) && !S.has(t)) { S.add(t); window.__collect(t); } };
          const scan = (n) => { if (!n) return; if (n.nodeType === 3) { if (!/^(SCRIPT|STYLE)$/.test(n.parentNode?.nodeName || '')) send(n.nodeValue); return; } if (n.nodeType !== 1 || /^(SCRIPT|STYLE)$/.test(n.nodeName)) return;
            for (const a of ['placeholder', 'aria-label', 'title']) send(n.getAttribute(a)); n.childNodes.forEach(scan); };
          const start = () => { scan(document.body); new MutationObserver((l) => l.forEach((m) => { if (m.type === 'characterData') scan(m.target); else if (m.type === 'attributes') send(m.target.getAttribute(m.attributeName)); else m.addedNodes.forEach(scan); })).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['placeholder', 'aria-label', 'title'] }); };
          if (document.body) start(); else document.addEventListener('DOMContentLoaded', start); })();""")
    # Tests never touch the real Firebase project: serve a blank config.
    ctx.route('**/js/config.js', lambda r: r.fulfill(status=200, body="export const firebaseConfig = { apiKey: '' };", headers={'content-type': 'text/javascript'}))
    # The web font comes from Google; tests run without internet, so serve an empty stylesheet.
    ctx.route('https://fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body='', headers={'content-type': 'text/css'}))
    ctx.add_init_script("window.__opened=[]; window.open=(u)=>{window.__opened.push(u); return null;}; window.print=()=>{};")
    pg = ctx.new_page()
    errs = []
    pg.on('console', lambda m: errs.append(f'{m.type}: {m.text}') if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append(f'PAGEERROR: {e}'))
    pg.on('dialog', lambda d: (errs.append('native dialog: ' + d.message), d.dismiss()))

    def go(h):
        pg.evaluate(f"location.hash='{h}'"); pg.wait_for_timeout(250)

    def dlg():
        return pg.locator('dialog[open]').last

    def open_sections():
        pg.evaluate("document.querySelectorAll('#shop-form details').forEach((d) => d.open = true)")

    def pin(code, wrong=None):
        # The PIN step before opening or closing a shift (first time: create the PIN).
        pg.wait_for_timeout(250)
        d = pg.locator('dialog[open]').last
        if 'PIN' not in d.locator('.sheet-head').inner_text(): return False
        if wrong:
            d.locator('[name=pin]').fill(wrong); d.get_by_role('button', name='Continue').click(); pg.wait_for_timeout(300)
        d.locator('[name=pin]').fill(code)
        if d.locator('[name=pin2]').count(): d.locator('[name=pin2]').fill(code); d.get_by_role('button', name='Save PIN').click()
        else: d.get_by_role('button', name='Continue').click()
        pg.wait_for_timeout(400)
        return True

    def stock_tool(name):
        # Wide screens show the button; phones keep it under "More".
        b = pg.locator(f'.head-actions [data-act={name}]')
        if b.is_visible(): b.click()
        else:
            pg.click('[data-act=tools]'); pg.wait_for_timeout(200)
            dlg().locator(f'[data-tool={name}]').click()
        pg.wait_for_timeout(150)

    def submit(label, review=False):
        dlg().get_by_role('button', name=label, exact=True).click(); pg.wait_for_timeout(250)
        if label in ('Receive into stock', 'Add to stock') and not review:
            pg.wait_for_timeout(450)  # a dearer delivery opens Prices to review; most steps here don't test it
            pr = pg.locator('dialog[open]', has_text='Prices to review')
            if pr.count(): pr.locator('button:has-text("Keep prices")').click(); pg.wait_for_timeout(250)

    pg.goto(URL); pg.wait_for_timeout(500)
    credit = 'Developed by Greenlight Developers · Author: Michael Kepha'
    check(pg.locator('.gate-card .credit p').inner_text() == credit and pg.locator('.gate-card .credit img').count() == 1, 'developer logo and credit on the start screen')
    pg.click('#g-local'); pg.wait_for_timeout(900)

    # --- App lock: nothing shows until the PIN is typed (first time: the owner creates it)
    def lock_type(code):
        for c in code: pg.locator(f'#app-lock [data-d="{c}"]').click()
        pg.wait_for_timeout(350)
    lk = pg.locator('#app-lock')
    check(lk.is_visible() and 'Create your PIN' in lk.inner_text(), 'the app opens behind a PIN screen (owner creates a PIN the first time)')
    pg.screenshot(path=OUT + 'app-lock-create.png')
    lock_type('2468'); check('Type the PIN again' in lk.inner_text(), 'the new PIN is typed twice')
    lock_type('1357'); check('not the same' in lk.inner_text() and 'Create your PIN' in lk.inner_text(), 'two different PINs: start again')
    lock_type('2468'); lock_type('2468')
    check(lk.count() == 0 and bool(data(pg)['meta']['settings'].get('memberPins')), 'PIN created; the app opens')
    check(pg.locator('.hero-figure').inner_text().startswith('TSh 0'), 'home loads in device mode')
    check(pg.locator('.getting-started').count() == 1, 'Home offers the shop setup')
    import base64
    PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGNk+M+AFTCNSmAAAKMvAQ9XWIhtAAAAAElFTkSuQmCC')
    pg.click('[data-act=setup]'); pg.wait_for_timeout(250)
    check('1 of' in dlg().locator('h2').inner_text(), 'setup guide opens at step 1')
    dlg().locator('[name=shopName]').fill('Greenlight Test Shop'); dlg().locator('[name=phone]').fill('0700 000 000')
    dlg().locator('#logo-file').set_input_files(files=[{'name': 'logo.png', 'mimeType': 'image/png', 'buffer': PNG}]); pg.wait_for_timeout(400)
    submit('Save and continue')
    dlg().locator('#pay-new').fill('Lipa Namba'); dlg().locator('#pay-add').click()
    submit('Save and continue'); submit('Save and continue'); submit('Save and continue'); submit('Save and continue')
    check('Your items' in dlg().inner_text(), 'setup reaches the last step (people skipped on a single device)')
    submit('Finish'); pg.wait_for_timeout(300)
    st = data(pg)['meta']['settings']
    check(st.get('shopName') == 'Greenlight Test Shop' and st.get('setupDone') is True and str(st.get('logo', '')).startswith('data:image'), 'setup saved the shop details and logo')
    check('Lipa Namba' in st.get('payMethods', []), 'a new payment method was added in setup')
    check(pg.locator('.getting-started').count() == 0, 'setup card goes away when done')
    check(pg.locator('.install-card').count() == 1, 'Home offers to install the app')
    pg.click('.install-card [data-act=install]'); pg.wait_for_timeout(200)
    check('Install the app' in dlg().inner_text() and 'Add to Home screen' in dlg().inner_text(), 'Install explains how on this device when the browser cannot prompt')
    dlg().get_by_role('button', name='OK').click(); pg.wait_for_timeout(150)
    pg.click('.install-card [data-act=install-later]'); pg.wait_for_timeout(200)
    check(pg.locator('.install-card').count() == 0, 'the install banner can be dismissed')

    # --- Settings
    go('#/settings')
    pg.fill('#shop-form [name=shopName]', 'Duka la Mama')
    pg.fill('#shop-form [name=phone]', '0755 111 222')
    pg.click('#shop-form button.primary'); pg.wait_for_timeout(300)
    check(pg.locator('#shop-name').inner_text() == 'Duka la Mama', 'shop name saved and shown in header')
    about = pg.locator('.about').inner_text()
    check('Greenlight Developers' in about and 'Michael Kepha' in about and pg.locator('.about-dev img').count() == 1, 'developer shown in Settings → About')
    check(pg.locator('.nav-credit').is_visible() == (W >= 900), 'credit in the side menu on computers only')

    # --- Light / dark theme
    bg = lambda: pg.evaluate("getComputedStyle(document.body).backgroundColor")
    check(bg() == 'rgb(244, 245, 247)', 'light theme by default (device is light)')
    pg.click('[data-theme-pick=dark]'); pg.wait_for_timeout(150)
    check(pg.evaluate("document.documentElement.dataset.theme") == 'dark' and bg() == 'rgb(17, 20, 24)', 'choosing Dark turns the app dark')
    pg.screenshot(path=OUT + 'dark-settings.png')
    pg.reload(); pg.wait_for_timeout(800)
    check(bg() == 'rgb(17, 20, 24)' and pg.locator('[data-theme-pick=dark].on').count() == 1, 'Dark is remembered after reopening')
    go('#/home'); pg.wait_for_timeout(200); pg.screenshot(path=OUT + 'dark-home.png', full_page=True)
    pg.click('#theme-btn'); pg.wait_for_timeout(150)
    check(bg() == 'rgb(244, 245, 247)', 'the top-bar button switches back to light')
    go('#/settings'); pg.click('[data-theme-pick=auto]'); pg.wait_for_timeout(150)
    check(pg.evaluate("document.documentElement.dataset.theme") is None and pg.evaluate("localStorage.getItem('theme')") is None, 'Automatic follows the device again')
    pg.emulate_media(color_scheme='dark'); pg.wait_for_timeout(150)
    check(bg() == 'rgb(17, 20, 24)', 'Automatic turns dark when the device is dark')
    pg.click('[data-theme-pick=light]'); pg.wait_for_timeout(150)
    check(bg() == 'rgb(244, 245, 247)', 'Light stays light even when the device is dark')
    pg.click('[data-theme-pick=auto]'); pg.emulate_media(color_scheme='light'); pg.wait_for_timeout(150)

    # --- Supplier
    go('#/orders?tab=suppliers')
    pg.click('[data-act=new-sup]')
    dlg().locator('[name=name]').fill('Bakhresa Wholesale')
    dlg().locator('[name=phone]').fill('0712 345 678')
    submit('Save')
    check(pg.locator('[data-sup]').count() == 1, 'supplier added')

    # --- Items
    def add_item(name, price, cost, stock, mn='', unit='pcs', sup=None):
        go('#/stock')
        pg.locator('[data-act=new]').first.click()
        d = dlg()
        d.locator('[name=name]').fill(name); d.locator('[name=price]').fill(str(price))
        d.locator('[name=cost]').fill(str(cost)); d.locator('[name=stock]').fill(str(stock))
        d.locator('[name=unit]').fill(unit)
        if mn != '': d.locator('[name=minStock]').fill(str(mn))
        if sup: d.locator('[name=supplierId]').select_option(label=sup)
        submit('Add item')
    add_item('Sugar 1kg', 3000, 2500, 20, 5, 'kg', 'Bakhresa Wholesale')
    add_item('Cooking oil 1L', 6000, 5000, 3, 4, 'bottle')
    add_item('Bar soap', 1500, 1000, 50, 5)
    check(pg.locator('#stock-list tbody tr').count() == 3, 'three items listed in stock')
    # duplicate name blocked
    pg.locator('[data-act=new]').first.click()
    dlg().locator('[name=name]').fill('sugar 1kg'); dlg().locator('[name=price]').fill('1')
    submit('Add item')
    check(pg.locator('dialog[open]').count() == 1 and pg.locator('.toast-err').count() >= 1, 'duplicate item name is refused')
    submit('Cancel') if False else dlg().locator('[data-close]').click()
    pg.wait_for_timeout(200)
    check(pg.locator('[data-nav=stock]').get_attribute('data-badge') == '1', 'low-stock badge on Stock tab (cooking oil)')

    # --- Sell
    go('#/sell')
    tiles = pg.locator('.tile')
    check(tiles.count() == 3, 'sell screen shows 3 item tiles')
    for _ in range(3): pg.locator('.tile', has_text='Sugar 1kg').click()
    pg.locator('.tile', has_text='Cooking oil').click()
    if W < 900:
        check(pg.locator('#cart-bar').is_visible(), 'cart bar visible on phone')
        pg.click('#cart-bar'); pg.wait_for_timeout(200)
    check('15,000' in pg.locator('.cart-foot .total-row').inner_text(), 'cart total TSh 15,000')
    # change qty via stepper +/- : add one soap via search+enter
    pg.click('[data-charge]'); pg.wait_for_timeout(200)
    d = dlg()
    d.locator('label.chip', has_text='M-Pesa').click()
    d.locator('[name=discount]').fill('500')
    d.locator('[name=cash]').fill('20000')
    pg.wait_for_timeout(100)
    check('5,500' in d.locator('#co-change').inner_text(), 'change due shown (TSh 5,500)')
    submit('Complete sale')
    pg.wait_for_timeout(400)
    check('Sale complete' in dlg().locator('h2').inner_text(), 'receipt shown after sale')
    dlg().locator('[data-share]').click()
    opened = pg.evaluate('window.__opened')
    check(len(opened) == 1 and 'wa.me' in opened[0] and 'TOTAL' in __import__('urllib.parse').parse.unquote(opened[0]), 'receipt shares to WhatsApp')
    submit('Next sale')
    sales = list(data(pg).get('sales', {}).values())
    check(len(sales) == 1 and sales[0]['total'] == 14500 and sales[0]['cogs'] == 12500 and sales[0]['pay'] == 'M-Pesa', 'sale saved: total 14,500, COGS 12,500, M-Pesa')
    check(item(pg, 'Sugar 1kg')['stock'] == 17 and item(pg, 'Cooking oil 1L')['stock'] == 2, 'stock reduced by the sale (17 sugar, 2 oil)')

    # barcode/search + Enter adds single match
    pg.fill('#pos-search', 'soap'); pg.press('#pos-search', 'Enter'); pg.wait_for_timeout(200)
    check(pg.locator('.tile.in', has_text='Bar soap').count() == 1, 'search + Enter adds the matching item')
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.locator('[data-clear]').click(); pg.wait_for_timeout(150)
    if W < 900: pg.mouse.click(10, 10); pg.wait_for_timeout(150)

    # --- Receive stock (weighted average cost)
    go('#/orders?tab=received')
    pg.click('[data-act=receive]'); pg.wait_for_timeout(200)
    d = dlg()
    d.locator('[name=supplierId]').select_option(label='Bakhresa Wholesale')
    d.locator('[name=ref]').fill('INV-77')
    row = d.locator('.line-row').first
    row.locator('.li-name').fill('Sugar 1kg'); row.locator('.li-name').dispatch_event('change')
    row.locator('.li-qty').fill('10'); row.locator('.li-cost').fill('2800')
    d.locator('[name=paid]').uncheck()
    pg.wait_for_timeout(100)
    check('28,000' in d.locator('#pf-total').inner_text(), 'purchase total TSh 28,000')
    submit('Add to stock', review=True)
    s = item(pg, 'Sugar 1kg')
    check(s['stock'] == 27 and abs(s['cost'] - 2611.11) < 0.01 and s['lastCost'] == 2800, f"receive stock: 27 in stock, avg cost {s['cost']:.2f}")
    check('28,000' in pg.locator('.row-btns.spread').inner_text(), 'unpaid supplier balance shown')
    pg.wait_for_timeout(700)
    check('Prices to review' in dlg().inner_text() and 'Sugar 1kg' in dlg().inner_text(), 'sugar arrived dearer (2,500 → 2,800): Prices to review opens')
    sugar_price = s['price']
    dlg().locator('button:has-text("Keep prices")').click(); pg.wait_for_timeout(300)
    check(item(pg, 'Sugar 1kg')['price'] == sugar_price, 'Keep prices leaves the selling price as it was')

    # --- Expense
    go('#/money?tab=expenses')
    pg.click('[data-act=add-exp]')
    d = dlg(); d.locator('[name=amount]').fill('1000'); d.locator('[data-c=Rent]').click()
    submit('Save')
    check(pg.locator('[data-exp]').count() == 1, 'expense recorded')

    # --- Adjust (damaged)
    go('#/stock')
    pg.locator('tr', has_text='Bar soap').click(); pg.wait_for_timeout(200)
    dlg().locator('[data-adjust]').click(); pg.wait_for_timeout(200)
    d = dlg(); d.locator('label.chip', has_text='Remove').click(); d.locator('[name=qty]').fill('2'); d.locator('[name=reason]').select_option('Damaged')
    submit('Save')
    check(item(pg, 'Bar soap')['stock'] == 48, 'damaged stock removed (48 soap)')

    # --- Profit report
    go('#/money?tab=report')
    pg.wait_for_timeout(300)
    txt = pg.locator('.statement').inner_text()
    for label, val in [('Sales', '14,500'), ('Cost of goods sold', '12,500'), ('Gross profit', '2,000'), ('Total expenses', '1,000'), ('Stock losses', '2,000'), ('Net profit', '−TSh 1,000')]:
        check(val in txt, f'report shows {label} {val}')
    pg.screenshot(path=OUT + 'report.png', full_page=True)
    pg.click('[data-act=trend]'); pg.wait_for_timeout(400)
    check(pg.locator('#trend svg.chart').count() == 1, '6-month chart renders')

    # --- RFQ
    go('#/orders?tab=rfq')
    pg.click('[data-act=gen]'); pg.wait_for_timeout(500)
    rfqs = list(data(pg).get('rfqs', {}).values())
    print('   rfqs:', [(r['supplierName'], [(l['name'], l['qty']) for l in r['lines']], r.get('auto')) for r in rfqs])
    check(len(rfqs) == 1 and rfqs[0]['lines'][0]['name'] == 'Cooking oil 1L' and rfqs[0]['lines'][0]['qty'] == 6, 'RFQ drafted for cooking oil, qty 6 (fill up to 8)')
    if pg.locator('dialog[open]').count() == 0: pg.locator('[data-rfq]').first.click(); pg.wait_for_timeout(200)
    d = dlg()
    d.locator('.line-row .li-qty').first.fill('12')
    d.locator('[data-print]').click(); pg.wait_for_timeout(400)
    check(list(data(pg)['rfqs'].values())[0]['lines'][0]['qty'] == 12, 'RFQ quantity edited and saved')
    doc = pg.locator('#print-root .doc')
    check(doc.is_visible() and 'Request for quotation' in doc.inner_text() and 'Cooking oil 1L' in doc.inner_text(), 'RFQ document preview opens with the items')
    pg.emulate_media(media='print')
    check(doc.is_visible() and not pg.locator('.topbar').is_visible() and not pg.locator('#print-root .doc-bar').is_visible(), 'printing / Save as PDF shows only the document')
    pdf = pg.pdf() if True else b''
    check(len(pdf) > 3000, f'Save as PDF produces a PDF file ({len(pdf)} bytes)')
    pg.emulate_media(media='screen')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(200)
    check(pg.locator('#print-root').count() == 0 and dlg().locator('[data-wa]').count() == 1, 'Back returns to the request')
    # choose columns: Unit left blank for the supplier, own column "Expiry date", no signature boxes
    d.locator('[data-layout]').click(); pg.wait_for_timeout(250)
    ed = dlg()
    check('Blank for supplier' in ed.inner_text() and 'Your own columns' in ed.inner_text(), 'Columns editor opens with Filled / Blank / Hidden choices')
    ed.locator('.lay-row', has=pg.locator('.lay-name:text-is("Unit")')).locator('label', has_text='Blank for supplier').click()
    ed.locator('#lay-new').fill('Expiry date'); ed.locator('[data-add-custom]').click()
    ed.locator('[name=part-signatures]').uncheck()
    pg.screenshot(path=OUT + 'columns-editor.png')
    ed.get_by_role('button', name='Apply').click(); pg.wait_for_timeout(250)
    d.locator('[data-print]').click(); pg.wait_for_timeout(400)
    doc_html = pg.locator('#print-root .doc').inner_html(); doc_txt = pg.locator('#print-root .doc').inner_text()
    check('Expiry date' in doc_txt and 'Unit' in doc_txt and 'Requested by' not in doc_txt and 'class="blank' in doc_html, 'RFQ shows the Unit title with blank boxes, the own column, and no signatures')
    pg.screenshot(path=OUT + 'rfq-columns.png', full_page=True)
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(200)
    st_layout = data(pg)['meta']['settings'].get('docLayout', {}).get('rfq', {})
    check(st_layout.get('cols', {}).get('unit') == 'blank' and st_layout.get('custom', [{}])[0].get('title') == 'Expiry date', 'layout saved as the default for new requests')
    check(list(data(pg)['rfqs'].values())[0].get('layout', {}).get('cols', {}).get('unit') == 'blank', 'and kept on this request')
    d.locator('[data-wa]').click(); pg.wait_for_timeout(200)
    check('REQUEST%20FOR%20QUOTATION' in pg.evaluate('window.__opened')[-1], 'RFQ sent via WhatsApp text')
    wa = pg.evaluate("decodeURIComponent(window.__opened[window.__opened.length - 1])")
    check('Unit: ______' in wa and 'Expiry date: ______' in wa and 'Price per unit: ______' in wa, 'WhatsApp text leaves the supplier fields as ______')
    check(list(data(pg)['rfqs'].values())[0]['status'] == 'sent', 'RFQ marked as sent')
    d.locator('[data-make-po]').click(); pg.wait_for_timeout(400)
    d = dlg()
    check(d.locator('.li-name').first.input_value() == 'Cooking oil 1L' and d.locator('.li-qty').first.input_value() == '12', 'Make purchase order fills the PO from the RFQ')
    d.locator('.li-cost').first.fill('5200')
    d.locator('[data-order]').click(); pg.wait_for_timeout(300)
    oil_po = next(p for p in data(pg)['pos'].values() if p.get('rfqId'))
    check(list(data(pg)['rfqs'].values())[0]['status'] == 'ordered' and oil_po['status'] == 'ordered' and oil_po['lines'][0]['cost'] == 5200, 'RFQ turned into an ordered PO at the quoted price')
    go('#/stock'); pg.click('[data-f=incoming]'); pg.wait_for_timeout(200)
    pg.locator('[data-recv]').first.click(); pg.wait_for_timeout(250)
    submit('Receive into stock'); pg.wait_for_timeout(300)
    check(item(pg, 'Cooking oil 1L')['stock'] == 14, 'PO goods received: oil 14')
    pg.click('[data-f=all]')
    check(pg.locator('[data-nav=stock]').get_attribute('data-badge') in ('', None), 'low-stock badge cleared')

    # --- Monthly auto RFQ runs once
    pg.evaluate("""(()=>{const d=JSON.parse(localStorage.getItem('shop-local-data-v1'));
       const i=Object.values(d.items).find(x=>x.name==='Bar soap'); i.stock=1;
       d.meta.settings.lastAutoRfq='2000-01'; localStorage.setItem('shop-local-data-v1',JSON.stringify(d));})()""")
    pg.reload(); pg.wait_for_timeout(2500)
    auto = [r for r in data(pg)['rfqs'].values() if r.get('auto')]
    check(len(auto) == 1 and auto[0]['lines'][0]['name'] == 'Bar soap', 'monthly RFQ created automatically for low items')
    pg.reload(); pg.wait_for_timeout(2500)
    check(len([r for r in data(pg)['rfqs'].values() if r.get('auto')]) == 1, 'monthly RFQ not duplicated on next open')

    # --- Void sale returns stock
    go('#/money?tab=sales')
    pg.locator('[data-sale]').first.click(); pg.wait_for_timeout(200)
    dlg().locator('[data-void]').click(); pg.wait_for_timeout(250)
    submit('Cancel sale'); pg.wait_for_timeout(300)
    check(item(pg, 'Sugar 1kg')['stock'] == 30, 'cancelled sale puts stock back (30 sugar)')
    go('#/money?tab=report'); pg.wait_for_timeout(300)
    check('TSh 0' in pg.locator('.statement .line').first.inner_text(), 'cancelled sale removed from report')

    # --- Import from Loyverse CSV
    csv = ('Handle,SKU,Name,Category,Sold by weight,Option 1 name,Option 1 value,Default price,Cost,Barcode,In stock [Main],Low stock [Main],Primary supplier\n'
           'rice,10001,Rice,Grains,N,,,2800,2200,600100,40,10,Mohamed Enterprises\n'
           'tshirt,10002,T-shirt,Clothes,N,Size,M,15000,9000,,5,2,\n'
           'tshirt,10003,,Clothes,N,Size,L,15000,9000,,4,2,\n'
           'sugar-1kg,,Sugar 1kg,Groceries,N,,,3200,2500,,,5,\n')
    go('#/stock'); stock_tool('import'); pg.wait_for_timeout(200)
    dlg().locator('input[type=file]').set_input_files(files=[{'name': 'export_items.csv', 'mimeType': 'text/csv', 'buffer': csv.encode()}])
    pg.wait_for_timeout(300)
    check('4' in dlg().locator('#imp-preview').inner_text(), 'import preview finds 4 rows')
    submit('Import'); pg.wait_for_timeout(300)
    names = sorted(i['name'] for i in data(pg)['items'].values())
    check('T-shirt M' in names and 'T-shirt L' in names and 'Rice' in names, 'Loyverse variants imported as separate items')
    check(item(pg, 'Sugar 1kg')['price'] == 3200 and item(pg, 'Sugar 1kg')['stock'] == 30, 'existing item updated, stock kept when blank')
    check(any(s['name'] == 'Mohamed Enterprises' for s in data(pg)['suppliers'].values()), 'supplier created from import')
    check(item(pg, 'Rice')['barcode'] == '600100', 'barcode imported')
    go('#/sell'); pg.fill('#pos-search', '600100'); pg.press('#pos-search', 'Enter'); pg.wait_for_timeout(200)
    check(pg.locator('.tile.in', has_text='Rice').count() == 1, 'scanning a barcode adds the item')

    # --- Loyverse services (Track stock = N) and variable-price items (blank price)
    csv2 = ('Handle,SKU,Name,Category,Track stock,Default price,Cost,In stock [Main],Low stock [Main],Optimal stock [Main]\n'
            'photocopy,10050,Photocopy,Offline Serives,N,100,0,,,\n'
            'online-app,10051,online Application,Goods,N,,0,,,\n'
            'chalk,10024,Chalk,Goods,Y,25,10,162,50,300\n')
    pg.evaluate("sessionStorage.removeItem('cart')"); go('#/home'); go('#/stock'); stock_tool('import'); pg.wait_for_timeout(200)
    dlg().locator('input[type=file]').set_input_files(files=[{'name': 'export_items.csv', 'mimeType': 'text/csv', 'buffer': csv2.encode()}])
    pg.wait_for_timeout(300); submit('Import'); pg.wait_for_timeout(300)
    check(item(pg, 'Photocopy')['service'] is True and item(pg, 'Photocopy')['stock'] == 0, 'Track stock = N imported as a service')
    check(item(pg, 'online Application')['variablePrice'] is True, 'blank price imported as variable price')
    ch = item(pg, 'Chalk')
    check(ch['minStock'] == 50 and ch['maxStock'] == 300 and ch['sku'] == '10024' and ch['service'] is False, 'low stock and optimal stock levels imported')
    check(pg.locator('#stock-list tr', has_text='online Application').locator('text=Variable').count() == 1, 'variable price shown in the stock list')
    go('#/sell')
    if pg.locator('[data-clear]').count(): pg.locator('[data-clear]').first.dispatch_event('click'); pg.wait_for_timeout(150)
    check('Enter price' in pg.locator('.tile', has_text='online Application').inner_text(), 'variable-price tile says Enter price')

    # --- Sample CSV, and imports that only change what is filled in
    go('#/stock'); stock_tool('import'); pg.wait_for_timeout(200)
    with pg.expect_download() as dl:
        dlg().locator('[data-sample]').click()
    sample = open(dl.value.path(), encoding='utf-8-sig').read()
    check(sample.startswith('Name,Category,SKU') and 'Bought in' in sample and 'Pieces in each' in sample and 'dozen' in sample, 'Import offers a sample CSV with every column')
    dlg().locator('input[type=file]').set_input_files(files=[{'name': 'shop-items-sample.csv', 'mimeType': 'text/csv', 'buffer': sample.encode()}])
    pg.wait_for_timeout(300)
    check('6 items found: 5 new, 1 to update' in dlg().locator('#imp-preview').inner_text(), 'preview counts new vs existing (Photocopy already exists)')
    submit('Import'); pg.wait_for_timeout(300)
    bic = item(pg, 'Blue Pen (Bic)'); prn = item(pg, 'Printing (price at sale)')
    check(bic['buyUnit'] == 'dozen' and bic['packSize'] == 12 and bic['price'] == 300 and bic['maxStock'] == 60, 'sample item: bought by the dozen, price and levels set')
    check(prn['service'] is True and prn['variablePrice'] is True, 'sample service with price at sale')
    sugar0 = item(pg, 'Sugar 1kg')
    levels_csv = 'Name,Price,Cost,In stock,Minimum stock,Maximum stock\nSugar 1kg,,,,7,21\n'
    go('#/stock'); stock_tool('import'); pg.wait_for_timeout(200)
    dlg().locator('input[type=file]').set_input_files(files=[{'name': 'levels.csv', 'mimeType': 'text/csv', 'buffer': levels_csv.encode()}])
    pg.wait_for_timeout(300)
    check('1 to update' in dlg().locator('#imp-preview').inner_text(), 'preview says the row updates an existing item')
    submit('Import'); pg.wait_for_timeout(300)
    s1 = item(pg, 'Sugar 1kg')
    check(s1['minStock'] == 7 and s1['maxStock'] == 21, 'levels-only file updates min and max')
    check(s1['price'] == sugar0['price'] and s1['cost'] == sugar0['cost'] and s1['stock'] == sugar0['stock'] and not s1.get('variablePrice'), 'empty cells keep the saved price, cost and stock')
    go('#/sell'); pg.wait_for_timeout(200)
    pg.locator('.tile', has_text='online Application').click(); pg.wait_for_timeout(200)
    check(dlg().locator('[name=price]').count() == 1, 'variable-price item asks for the price')
    dlg().locator('[name=price]').fill('5000'); submit('Add to sale')
    pg.locator('.tile', has_text='Photocopy').click(); pg.locator('.tile', has_text='Photocopy').click(); pg.wait_for_timeout(150)
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.click('[data-charge]'); pg.wait_for_timeout(200); submit('Complete sale'); pg.wait_for_timeout(300)
    last = max(data(pg)['sales'].values(), key=lambda x: x['ts'])
    check(last['total'] == 5200, f"sale with typed price 5,000 + 2 photocopies = 5,200 (got {last['total']})")
    check(item(pg, 'Photocopy')['stock'] == 0, 'service stock not reduced by a sale')
    pg.keyboard.press('Escape'); pg.wait_for_timeout(200)

    # --- Minimum / maximum stock levels
    go('#/stock'); stock_tool('levels'); pg.wait_for_timeout(250)
    row = dlg().locator('tr', has_text='Chalk')
    row.locator('.lv-min').fill('200'); row.locator('.lv-max').fill('150')
    submit('Save levels')
    check(dlg().count() == 1 and item(pg, 'Chalk')['maxStock'] == 300, 'maximum below minimum is refused')
    row.locator('.lv-max').fill('400')
    dlg().locator('[data-fill]').click() if dlg().locator('[data-fill]').count() else None
    submit('Save levels'); pg.wait_for_timeout(300)
    ch = item(pg, 'Chalk')
    check(ch['minStock'] == 200 and ch['maxStock'] == 400, 'min / max saved from the levels table')
    check(all(i['maxStock'] > 0 for i in data(pg)['items'].values() if not i.get('service') and i.get('active', True) and i.get('minStock', 0) > 0), 'suggested maximums filled for items with a minimum')
    check(pg.locator('#stock-list tr', has_text='Chalk').inner_text().count('400') >= 1, 'maximum shown in the stock list')
    go('#/orders?tab=rfq'); pg.click('[data-act=gen]'); pg.wait_for_timeout(400)
    rf = [r for r in data(pg)['rfqs'].values() if any(l['name'] == 'Chalk' for l in r['lines'])]
    chalk_line = next(l for l in rf[-1]['lines'] if l['name'] == 'Chalk') if rf else {}
    check(chalk_line.get('qty') == 238, f"order fills Chalk up to its maximum: 400 − 162 = 238 (got {chalk_line.get('qty')})")
    pg.keyboard.press('Escape'); pg.wait_for_timeout(150)

    # --- Purchase orders: order → on order in Stock → receive part → receive the rest
    def pos_(): return list(data(pg).get('pos', {}).values())
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    go('#/orders?tab=pos'); pg.click('[data-act=po-low]'); pg.wait_for_timeout(400)
    chalk_po = next((p for p in pos_() if any(l['name'] == 'Chalk' for l in p['lines'])), None)
    check(chalk_po is not None and chalk_po['status'] == 'draft', 'Fill from low stock drafts a purchase order')
    cl = next(l for l in chalk_po['lines'] if l['name'] == 'Chalk')
    check(cl['qty'] == 238 and cl['cost'] == 10, f"PO line fills Chalk to its maximum at the last cost (got {cl['qty']} @ {cl['cost']})")
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    pg.locator('[data-po]', has_text=chalk_po['no']).click(); pg.wait_for_timeout(250)
    dlg().locator('[data-print]').click(); pg.wait_for_timeout(300)
    check(len(pos_()) == len([p for p in pos_()]) and sum(1 for p in pos_() if p['no'] == chalk_po['no']) == 1, 'printing a PO does not duplicate it')
    check('Purchase order' in pg.locator('#print-root .doc').inner_text() and 'Chalk' in pg.locator('#print-root .doc').inner_text(), 'PO document preview shows the order')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(200)
    dlg().locator('[data-order]').click(); pg.wait_for_timeout(300)
    chalk_po = next(p for p in pos_() if p['no'] == chalk_po['no'])
    check(chalk_po['status'] == 'ordered', 'PO marked as ordered')
    go('#/stock'); row = pg.locator('#stock-list tr', has_text='Chalk').inner_text()
    check('On order' in row and '+238 on order' in row, 'Stock shows Chalk as On order (+238)')
    go('#/orders?tab=pos')
    if pg.locator('[data-act=po-low]').is_enabled(): pg.click('[data-act=po-low]'); pg.wait_for_timeout(300)
    check(not any(any(l['name'] == 'Chalk' for l in p['lines']) for p in pos_() if p['status'] == 'draft'), 'Chalk is not ordered twice')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    # receive part
    go('#/stock'); pg.click('[data-f=incoming]'); pg.wait_for_timeout(200)
    check(pg.locator('[data-incoming]').count() >= 1, 'Incoming tab lists the ordered PO')
    pg.locator('[data-incoming]', has_text=chalk_po['no']).locator('[data-recv]').click(); pg.wait_for_timeout(250)
    r = dlg().locator('tr[data-idx]', has_text='Chalk')
    check(r.locator('.rv-qty').input_value() == '238', 'receive form is filled with the quantity to come')
    r.locator('.rv-qty').fill('200'); r.locator('.rv-cost').fill('12')
    check(dlg().locator('#rv-short-wrap').is_visible(), 'short delivery offers to close the order')
    submit('Receive into stock'); pg.wait_for_timeout(400)
    ch = item(pg, 'Chalk'); chalk_po = next(p for p in pos_() if p['no'] == chalk_po['no'])
    check(ch['stock'] == 362, f"stock goes up automatically: 162 + 200 = 362 (got {ch['stock']})")
    check(abs(ch['cost'] - (162 * 10 + 200 * 12) / 362) < 0.01, f"average cost updated to {ch['cost']:.2f}")
    check(chalk_po['status'] == 'partial', 'PO is partly received')
    pg.click('[data-f=all]'); pg.wait_for_timeout(200); row = pg.locator('#stock-list tr', has_text='Chalk').inner_text()
    check('+38 on order' in row, 'the 38 still to come stay on order')
    # receive the rest
    pg.click('[data-f=incoming]'); pg.wait_for_timeout(200)
    pg.locator('[data-incoming]', has_text=chalk_po['no']).locator('[data-recv]').click(); pg.wait_for_timeout(250)
    submit('Receive into stock'); pg.wait_for_timeout(400)
    chalk_po = next(p for p in pos_() if p['no'] == chalk_po['no'])
    check(item(pg, 'Chalk')['stock'] == 400 and chalk_po['status'] == 'received', 'second delivery completes the PO: Chalk 400')
    rec = [p for p in data(pg)['purchases'].values() if p.get('poNo') == chalk_po['no']]
    check(len(rec) == 2, 'each delivery is saved against the PO')
    # a new PO by hand, then cancel it
    go('#/orders?tab=pos'); pg.click('[data-act=new-po]'); pg.wait_for_timeout(250)
    first = dlg().locator('.line-row').first
    first.locator('.li-name').fill('Rice'); first.locator('.li-name').dispatch_event('change'); first.locator('.li-qty').fill('10'); first.locator('.li-cost').fill('2000')
    n0 = len(pos_()); submit('Save draft'); pg.wait_for_timeout(300)
    rice_po = next(p for p in pos_() if any(l['name'] == 'Rice' for l in p['lines']))
    check(len(pos_()) == n0 + 1 and rice_po['total'] == 20000, 'new PO saved with total TSh 20,000')
    pg.locator('[data-po]', has_text=rice_po['no']).click(); pg.wait_for_timeout(250); dlg().locator('[data-order]').click(); pg.wait_for_timeout(300)
    go('#/stock'); check('on order' in pg.locator('#stock-list tr', has=pg.locator('b:text-is("Rice")')).inner_text().lower(), 'ordered rice shows as on order in Stock')
    go('#/orders?tab=pos')
    pg.locator('[data-po]', has_text=rice_po['no']).click(); pg.wait_for_timeout(250); dlg().locator('[data-del]').click(); pg.wait_for_timeout(250)
    dlg().get_by_role('button', name='Delete order', exact=True).click(); pg.wait_for_timeout(300)
    check(not any(p['no'] == rice_po['no'] for p in pos_()), 'an ordered PO that has not arrived can be deleted')
    go('#/stock'); check('on order' not in pg.locator('#stock-list tr', has=pg.locator('b:text-is("Rice")')).inner_text().lower(), 'deleted order no longer shows as on order in Stock')
    go('#/orders?tab=pos')
    # quotation request → purchase order
    go('#/orders?tab=rfq')
    open_rfq = next(({**r, 'id': k} for k, r in data(pg)['rfqs'].items() if r['status'] in ('draft', 'sent')), None)
    if open_rfq:
        pg.locator('[data-rfq]', has_text=open_rfq['no']).first.click(); pg.wait_for_timeout(250)
        dlg().locator('[data-make-po]').click(); pg.wait_for_timeout(500)
        made = [p for p in pos_() if p.get('rfqId') == open_rfq['id']]
        check(len(made) == 1 and data(pg)['rfqs'][open_rfq['id']]['status'] == 'ordered', 'a quotation request becomes a purchase order')
        if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    go('#/home')
    check(pg.locator('text=Expected deliveries').count() == (1 if any(p['status'] in ('ordered', 'partial') for p in pos_()) else 0), 'Home shows expected deliveries when orders are open')

    # --- Customers, credit, % discount, VAT, refunds and sales reports
    go('#/settings')
    open_sections(); pg.fill('#shop-form [name=taxRate]', '18'); pg.fill('#shop-form [name=receiptFooter]', 'Asante sana!')
    pg.click('#shop-form button.primary'); pg.wait_for_timeout(300)
    def sell(names, pay='Cash', discount='', customer=''):
        go('#/sell')
        if pg.locator('[data-clear]').count(): pg.locator('[data-clear]').first.dispatch_event('click'); pg.wait_for_timeout(100)
        for n in names: pg.locator('.tile', has_text=n).first.click()
        if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
        pg.click('[data-charge]'); pg.wait_for_timeout(200)
        d = dlg()
        d.locator(f'label.chip:has-text("{pay}")').click()
        if discount: d.locator('[name=discount]').fill(discount)
        if customer: d.locator('[name=customer]').fill(customer)
        d.locator('[name=cash]').dispatch_event('input'); pg.wait_for_timeout(100)
        return d
    sugar0 = item(pg, 'Sugar 1kg')['stock']
    d = sell(['Sugar 1kg', 'Sugar 1kg'], 'Credit')
    check('needs a customer' in d.locator('#co-cust').inner_text(), 'credit sale asks for a customer')
    submit('Complete sale')
    check(dlg().count() == 1 and pg.locator('.toast-err').count() >= 1, 'credit sale without a customer is refused')
    d.locator('[name=customer]').fill('Mama Asha — 0712000111'); d.locator('[name=discount]').fill('10%'); d.locator('[name=cash]').dispatch_event('input'); pg.wait_for_timeout(100)
    check('5,760' in d.locator('#co-total').inner_text() and 'VAT 18%' in d.locator('#co-sub').inner_text(), '10% discount and VAT shown at checkout: 6,400 → 5,760')
    check('New customer' in d.locator('#co-cust').inner_text(), 'a new customer is added from the till')
    submit('Complete sale'); pg.wait_for_timeout(400)
    cust = next(c for c in data(pg)['customers'].values() if c['name'] == 'Mama Asha')
    credit_sale = max(data(pg)['sales'].values(), key=lambda x: x['ts'])
    check(cust['phone'] == '0712000111' and cust['balance'] == 5760, f"Mama Asha owes 5,760 (got {cust['balance']})")
    check(credit_sale['credit'] and credit_sale['discount'] == 640 and credit_sale['tax'] == 879, f"sale saved as credit with 640 discount and VAT 879 (got {credit_sale['discount']}, {credit_sale.get('tax')})")
    rtxt = dlg().inner_text()
    check('now owes' in rtxt and 'Includes VAT 18%' in rtxt, 'receipt shows the balance owed and the VAT')
    dlg().locator('[data-print]').click(); pg.wait_for_timeout(250)
    check('Asante sana!' in pg.locator('#print-root .doc').inner_text(), 'receipt PDF uses the receipt footer')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(150)
    # refund one sugar
    dlg().locator('[data-refund]').click(); pg.wait_for_timeout(300)
    dlg().locator('.rf-qty').first.fill('1'); dlg().locator('.rf-qty').first.dispatch_event('input')
    check('2,880' in dlg().locator('#rf-total').inner_text(), 'refund of 1 of 2 gives back half the discounted total: 2,880')
    dlg().locator('[name=reason]').fill('Torn bag'); submit('Refund'); pg.wait_for_timeout(400)
    cust = next(c for c in data(pg)['customers'].values() if c['name'] == 'Mama Asha')
    check(item(pg, 'Sugar 1kg')['stock'] == sugar0 - 1 and cust['balance'] == 2880, f"refund returns stock and takes 2,880 off the account (owes {cust['balance']})")
    orig = data(pg)['sales'][credit_sale['id']] if credit_sale.get('id') in data(pg)['sales'] else next(v for k, v in data(pg)['sales'].items() if v.get('no') == credit_sale['no'])
    check(orig.get('refunded') == 2880, 'original receipt shows what was refunded')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    # customer pays part
    go('#/money?tab=customers')
    check('2,880' in pg.locator('main').inner_text() and 'Mama Asha' in pg.locator('main').inner_text(), 'Customers tab shows who owes what')
    pg.locator('[data-cust]', has_text='Mama Asha').click(); pg.wait_for_timeout(250)
    dlg().locator('[data-pay]').click(); pg.wait_for_timeout(250)
    dlg().locator('[name=amount]').fill('2000'); submit('Save payment'); pg.wait_for_timeout(300)
    cust = next(c for c in data(pg)['customers'].values() if c['name'] == 'Mama Asha')
    check(cust['balance'] == 880 and len(data(pg).get('payments', {})) == 1, f"payment of 2,000 recorded: owes 880 (got {cust['balance']})")
    pg.locator('[data-cust]', has_text='Mama Asha').click(); pg.wait_for_timeout(250)
    dlg().locator('[data-remind]').click(); pg.wait_for_timeout(150)
    check('255712000111' in pg.evaluate('window.__opened')[-1], 'WhatsApp reminder goes to the customer\'s number')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    # reports
    go('#/money?tab=breakdown')
    txt = pg.locator('main').inner_text()
    check('Gross sales' in txt and 'Refunds' in txt and 'Net sales' in txt, 'Sales by… shows the Loyverse-style summary')
    check('Sugar 1kg' in pg.locator('table').inner_text(), 'sales by item lists the items')
    pg.click('[data-by=pay]'); pg.wait_for_timeout(200)
    check('Credit' in pg.locator('table').inner_text(), 'sales by payment type includes Credit')
    pg.click('[data-by=category]'); pg.wait_for_timeout(200)
    check('Groceries' in pg.locator('table').inner_text(), 'sales by category works')
    go('#/money?tab=sales'); pg.fill('#rc-q', 'Refund'); pg.wait_for_timeout(300)
    pg.fill('#rc-q', 'Sugar'); pg.wait_for_timeout(300)
    check('Refund' in pg.locator('main').inner_text(), 'receipts list shows refunds and can be searched')
    go('#/settings'); open_sections(); pg.fill('#shop-form [name=taxRate]', '0'); pg.click('#shop-form button.primary'); pg.wait_for_timeout(200)

    # --- Stock count of many items
    chalk0 = item(pg, 'Chalk')['stock']; rice0 = item(pg, 'Rice')['stock']
    go('#/stock'); stock_tool('count'); pg.wait_for_timeout(300)
    dlg().locator('tr', has_text='Chalk').locator('.ct-n').fill(str(chalk0 - 5))
    dlg().locator('tr', has_text='Rice').locator('.ct-n').fill(str(rice0))
    check('2 counted · 1 different' in dlg().locator('#ct-sum').inner_text(), 'count screen shows what differs')
    submit('Save count'); pg.wait_for_timeout(300)
    adj = [a for a in data(pg)['adjustments'].values() if a['reason'] == 'Stock count' and a['name'] == 'Chalk']
    check(item(pg, 'Chalk')['stock'] == chalk0 - 5 and adj and adj[-1]['qty'] == -5 and item(pg, 'Rice')['stock'] == rice0, 'only the item that differed was corrected (Chalk −5)')

    # --- Hold a sale and pick it up again
    go('#/sell')
    if pg.locator('[data-clear]').count(): pg.locator('[data-clear]').first.dispatch_event('click'); pg.wait_for_timeout(100)
    rice_tile = pg.locator('.tile:has(.tile-name:text-is("Rice"))')
    rice_tile.click(); rice_tile.click()
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.locator('[data-hold]').first.click(); pg.wait_for_timeout(200)
    dlg().locator('[name=name]').fill('School order'); submit('Hold sale'); pg.wait_for_timeout(200)
    check(pg.locator('[data-held]').count() == 1 and pg.locator('.cart-line').count() == 0, 'sale held and the till is free')
    pg.click('[data-held]'); pg.wait_for_timeout(200)
    check('School order' in dlg().inner_text(), 'held sales list shows it')
    dlg().locator('[data-resume]').first.click(); pg.wait_for_timeout(200)
    check(pg.locator('.cart-line').count() == 1 and pg.locator('[data-held]').count() == 0, 'held sale opened back into the till')
    pg.locator('[data-clear]').first.dispatch_event('click'); pg.wait_for_timeout(100)

    # --- Shifts: open with a float, sell for cash, take cash out, close with a count
    go('#/settings'); open_sections(); pg.check('#shop-form [name=useShifts]'); pg.click('#shop-form button.primary'); pg.wait_for_timeout(300)
    go('#/sell')
    check('No shift open' in pg.locator('#pos-tools').inner_text(), 'Sell asks to open a shift')
    pg.locator('#pos-tools [data-shift]').click(); pg.wait_for_timeout(200)
    dlg().locator('[name=cash]').fill('20000'); submit('Open shift'); pg.wait_for_timeout(300)
    check(pg.locator('dialog[open] .sheet-head', has_text='PIN').count() == 1, 'opening a shift asks for the PIN')
    pin('2468')
    check(all(len(v) == 64 for v in data(pg)['meta']['settings'].get('memberPins').values() if v), 'the PIN is saved only as a hash')
    check(pg.locator('#pos-tools').inner_text().startswith('Shift'), 'shift opened')
    pg.locator('.tile:has(.tile-name:text-is("Rice"))').click()
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.click('[data-charge]'); pg.wait_for_timeout(200); dlg().locator('label.chip:has-text("Cash")').first.click(); submit('Complete sale'); pg.wait_for_timeout(300)
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    rice_price = item(pg, 'Rice')['price']
    pg.locator('#pos-tools [data-shift]').click(); pg.wait_for_timeout(250)
    dlg().locator('[data-move=out]').click(); pg.wait_for_timeout(200)
    dlg().locator('[name=amount]').fill('1000'); dlg().locator('[name=note]').fill('Transport'); submit('Save'); pg.wait_for_timeout(400)
    expected = pg.evaluate("import('/js/store.js').then(({ store }) => store.shiftFigures(store.myOpenShift()).expected)")
    day_cash = pg.evaluate("import('/js/store.js').then(({ store }) => { const f = store.dayFigures(undefined, 0); return f.rows.find((r) => r.method === f.cashName).expected; })")
    check(expected == 20000 + day_cash - 1000 and f'{expected:,}' in dlg().inner_text(), f'one drawer: the shift expects opening 20,000 + all cash taken in today {day_cash:,} − 1,000 taken out = {expected:,}')
    dlg().locator('[data-close-shift]').click(); pg.wait_for_timeout(300)
    check('PIN' in dlg().inner_text(), 'closing a shift asks for the PIN')
    pin('2468', wrong='1111')
    check('Should be' in dlg().inner_text() and 'M-Pesa' in dlg().inner_text() and pg.locator('[data-dayclose]').count() == 0, 'Close shift lists every money line (there is no separate Close day)')
    submit('Close shift'); pg.wait_for_timeout(300)
    check(dlg().count() == 1 and not data(pg).get('dayclose'), 'the shift cannot close without counting the cash')
    dlg().locator('tr[data-m="Cash"] .dc-count').fill(str(expected - 500)); dlg().locator('tr[data-m="Cash"] .dc-count').dispatch_event('input')
    check('Short' in dlg().locator('tr[data-m="Cash"] .dc-diff').inner_text() and 'Not checked' in dlg().locator('tr[data-m="M-Pesa"] .dc-diff').inner_text(), 'closing shows short 500; mobile money not checked')
    submit('Close shift'); pg.wait_for_timeout(500)
    sh = list(data(pg)['shifts'].values())[-1]
    dcs = list(data(pg).get('dayclose', {}).values())
    check(sh.get('closedAt') and sh['difference'] == -500 and sh['expectedCash'] == expected and len(dcs) == 1 and dcs[0]['shiftId'] and dcs[0]['totalDiff'] == -500, 'closing the shift closes the day: both saved with short 500')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    go('#/settings'); open_sections(); pg.uncheck('#shop-form [name=useShifts]'); pg.click('#shop-form button.primary'); pg.wait_for_timeout(200)

    # --- Weekly purchase orders (run on the first open of the week)
    pg.evaluate("""(()=>{const d=JSON.parse(localStorage.getItem('shop-local-data-v1')); d.meta.settings.lastAutoPo='2000-01-03';
       d.pos=d.pos||{}; d.pos['auto-2000-01-03-any']={no:'PO-OLD',status:'draft',auto:true,lines:[],ts:1,supplierName:'Any supplier',total:0};
       localStorage.setItem('shop-local-data-v1',JSON.stringify(d));})()""")
    pg.reload(); pg.wait_for_timeout(2500)
    autos = [k for k, p in data(pg)['pos'].items() if p.get('auto')]
    week = data(pg)['meta']['settings']['lastAutoPo']
    check(any(k.startswith(f'auto-{week}-') for k in autos), f'weekly purchase orders drafted for the week of {week}')
    check('auto-2000-01-03-any' not in data(pg)['pos'], "last week's untouched automatic draft was replaced")
    n_auto = len(autos); pg.reload(); pg.wait_for_timeout(2500)
    check(len([1 for p in data(pg)['pos'].values() if p.get('auto')]) == n_auto, 'weekly orders are not repeated in the same week')

    # --- Month-end closing
    go('#/money?tab=report')
    pg.click('[data-act=close-month]'); pg.wait_for_timeout(300)
    d = dlg()
    d.locator('.sal-name').first.fill('Juma'); d.locator('.sal-amt').first.fill('100000')
    d.locator('[name=maintenancePct]').fill('10'); d.locator('[name=otherSavings]').fill('5000'); d.locator('[name=otherLabel]').fill('Emergencies')
    d.locator('.sal-amt').first.dispatch_event('input'); pg.wait_for_timeout(100)
    res = d.locator('#cl-result').inner_text()
    check('Salaries' in res and 'Profit you can take' in res and 'Keep for restocking' in res, 'closing shows salaries, savings and profit you can take')
    submit('Close the month'); pg.wait_for_timeout(500)
    cl = data(pg).get('closings', {})
    c0 = next(iter(cl.values())) if cl else {}
    check(c0.get('salaries') == 100000 and c0.get('otherSavings') == 5000 and c0.get('takeHome') == c0.get('netProfit') - c0.get('maintenance') - 5000, f"month closed: take home {c0.get('takeHome')}")
    check(any(e['category'] == 'Salaries' and e['amount'] == 100000 for e in data(pg)['expenses'].values()), 'salaries saved as an expense for the month')
    check('Month-end closing' in pg.locator('#print-root .doc').inner_text(), 'closing report opens for PDF')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(200)
    check('is closed' in pg.locator('.closing-card').inner_text(), 'Profit tab shows the month is closed')
    check(data(pg)['meta']['settings']['salaryList'][0]['name'] == 'Juma', 'salary list remembered for next month')

    # --- Quotation for a customer → invoice on account
    go('#/sell')
    if pg.locator('[data-clear]').count(): pg.locator('[data-clear]').first.dispatch_event('click'); pg.wait_for_timeout(100)
    rt = pg.locator('.tile:has(.tile-name:text-is("Rice"))'); rt.click(); rt.click(); rt.click()
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.locator('[data-quote]').first.click(); pg.wait_for_timeout(250)
    mama = next(c for c in data(pg)['customers'].values() if c['name'] == 'Mama Asha')
    mama_id = next(k for k, c in data(pg)['customers'].items() if c['name'] == 'Mama Asha')
    dlg().locator('[name=customerId]').select_option(mama_id); submit('Save quotation'); pg.wait_for_timeout(400)
    q = next(iter(data(pg).get('quotes', {}).values()), {})
    rice_p = item(pg, 'Rice')['price']; rice_s = item(pg, 'Rice')['stock']
    check(q.get('total') == 3 * rice_p and q.get('customer') == 'Mama Asha', f"quotation saved for Mama Asha: {q.get('total')}")
    check(pg.locator('.cart-line').count() == 0, 'the till is cleared after quoting')
    dlg().locator('[data-print]').click(); pg.wait_for_timeout(250)
    check('Quotation' in pg.locator('#print-root .doc').inner_text() and 'Accepted by' in pg.locator('#print-root .doc').inner_text(), 'quotation PDF ready')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(150)
    dlg().locator('[data-invoice]').click(); pg.wait_for_timeout(250)
    dlg().get_by_role('button', name='Invoice on account').click(); pg.wait_for_timeout(500)
    mama2 = next(c for c in data(pg)['customers'].values() if c['name'] == 'Mama Asha')
    check(mama2['balance'] == mama['balance'] + 3 * rice_p and item(pg, 'Rice')['stock'] == rice_s - 3, 'invoicing puts it on her account and takes the stock out')
    check('Bill to' in pg.locator('#print-root .doc').inner_text(), 'invoice PDF opens')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(150)
    go('#/money?tab=quotes')
    check('Invoiced' in pg.locator('main').inner_text(), 'Quotations tab shows it as invoiced')

    # --- Bought in boxes, sold in pieces
    go('#/stock'); pg.locator('#stock-list tr', has_text='Bar soap').click(); pg.wait_for_timeout(250)
    dlg().locator('[data-edit]').click(); pg.wait_for_timeout(250)
    dlg().locator('[name=buyKind]').select_option('box'); dlg().locator('[name=packSize]').fill('24'); dlg().locator('[name=packCost]').fill('24000')
    check(dlg().locator('[name=cost]').input_value() == '1000', 'price per box fills the cost per piece (24,000 / 24 = 1,000)')
    check('1 box = 24 pcs' in dlg().locator('[data-rule]').inner_text(), 'form explains 1 box = 24 pcs')
    pg.screenshot(path=OUT + 'item-buying.png')
    submit('Save changes'); pg.wait_for_timeout(300)
    check(item(pg, 'Bar soap')['buyUnit'] == 'box' and item(pg, 'Bar soap')['packSize'] == 24, 'item bought in boxes of 24')
    # a dozen is always 12
    go('#/stock?new=1'); pg.wait_for_timeout(250)
    dlg().locator('[name=name]').fill('Pens blue'); dlg().locator('[name=price]').fill('300')
    dlg().locator('[name=buyKind]').select_option('dozen')
    check(dlg().locator('[name=packSize]').input_value() == '12', 'choosing Dozen sets 12 pieces')
    dlg().locator('[name=packCost]').fill('2400'); submit('Add item'); pg.wait_for_timeout(300)
    pens = item(pg, 'Pens blue')
    check(pens['buyUnit'] == 'dozen' and pens['packSize'] == 12 and abs(pens['cost'] - 200) < 0.01, 'new item: pens bought by the dozen at 200 each')
    soap0 = item(pg, 'Bar soap')['stock']
    go('#/orders?tab=pos'); pg.click('[data-act=new-po]'); pg.wait_for_timeout(250)
    r0 = dlg().locator('.line-row').first
    r0.locator('.li-name').fill('Bar soap'); r0.locator('.li-name').dispatch_event('change')
    check(r0.locator('.li-unit').input_value() == '24' and r0.locator('.li-cost').input_value() == '24000', 'order line offers boxes first, at the price per box')
    r0.locator('.li-qty').fill('2'); r0.locator('.li-qty').dispatch_event('input')
    check('48 pcs' in r0.locator('.li-pack').inner_text(), 'order line shows 2 boxes = 48 pcs')
    r1 = dlg().locator('.line-row').nth(1)
    r1.locator('.li-name').fill('Pens blue'); r1.locator('.li-name').dispatch_event('change'); r1.locator('.li-qty').fill('5'); r1.locator('.li-qty').dispatch_event('input')
    check(dlg().locator('#po-total').inner_text().replace('\u00a0', ' ').endswith('60,000'), 'PO total: 2 boxes x 24,000 + 5 dozen x 2,400 = 60,000')
    pg.screenshot(path=OUT + 'po-units.png')
    dlg().locator('[data-print]').click(); pg.wait_for_timeout(250)
    pg.screenshot(path=OUT + 'po-doc.png', full_page=True)
    doc = pg.locator('#print-root .doc').inner_text()
    check('Box of 24 pcs' in doc and '48 pcs' in doc and 'Dozen of 12 pcs' in doc and '60 pcs' in doc, 'purchase order PDF shows boxes, dozens and total pieces')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(150)
    soap_po = next(p for p in pos_() if any(l['name'] == 'Pens blue' for l in p['lines']))
    sl = next(l for l in soap_po['lines'] if l['name'] == 'Bar soap')
    check(sl['qty'] == 48 and sl['inPacks'] and sl['buyUnit'] == 'box', 'PO stores 48 pcs, ordered as boxes')
    dlg().locator('[data-order]').click(); pg.wait_for_timeout(300)
    go('#/stock'); pg.click('[data-f=incoming]'); pg.wait_for_timeout(200)
    check('2 boxes' in pg.locator('[data-incoming]', has_text=soap_po['no']).inner_text(), 'Incoming shows Bar soap 2 boxes')
    pg.locator('[data-incoming]', has_text=soap_po['no']).locator('[data-recv]').click(); pg.wait_for_timeout(250)
    tr = dlg().locator('tr[data-idx]', has_text='Bar soap')
    check(tr.locator('.rv-qty').input_value() == '2' and tr.locator('.rv-per').input_value() == '24', 'receive form counts 2 boxes of 24')
    check('48 pcs' in tr.locator('.rv-pcs').inner_text(), 'and shows = 48 pcs into stock')
    pg.screenshot(path=OUT + 'receive-units.png')
    submit('Receive into stock'); pg.wait_for_timeout(400)
    check(item(pg, 'Bar soap')['stock'] == soap0 + 48, f"receiving 2 boxes adds 48 pieces to stock ({soap0} + 48)")
    check(item(pg, 'Pens blue')['stock'] == 60, 'receiving 5 dozen pens adds 60 pens')
    pg.click('[data-f=all]')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    # the owner deletes the received order: stock comes back out, delivery record goes
    n_purch = len([p for p in data(pg)['purchases'].values() if p.get('poNo') == soap_po['no']])
    go('#/orders?tab=pos'); pg.locator('[data-po]', has_text=soap_po['no']).click(); pg.wait_for_timeout(250)
    dlg().locator('[data-del]').click(); pg.wait_for_timeout(300)
    warn = dlg().inner_text()
    check('2 boxes' in warn and '48 pcs' in warn and '60,000' in warn, 'delete warning lists boxes coming out of stock and the TSh 60,000 purchase')
    pg.screenshot(path=OUT + 'delete-received.png')
    dlg().get_by_role('button', name='Delete and take out of stock').click(); pg.wait_for_timeout(400)
    check(n_purch == 1 and not any(p.get('poNo') == soap_po['no'] for p in data(pg)['purchases'].values()), 'its delivery record is removed')
    check(not any(p['no'] == soap_po['no'] for p in pos_()) and item(pg, 'Bar soap')['stock'] == soap0 and item(pg, 'Pens blue')['stock'] == 0, f'received order deleted: soap back to {soap0}, pens back to 0')
    # losses: the owner clears the month
    adj = [a for a in data(pg).get('adjustments', {}).values()]
    stock_before = {i['name']: i['stock'] for i in data(pg)['items'].values()}
    go('#/money?tab=losses')
    check(pg.locator('[data-adj]').count() == len(adj) and len(adj) > 0, f'Losses tab lists the {len(adj)} stock adjustments this month')
    pg.screenshot(path=OUT + 'losses.png', full_page=True)
    pg.click('[data-act=clear-all]'); pg.wait_for_timeout(200)
    dlg().get_by_role('button', name='Clear all').click(); pg.wait_for_timeout(400)
    check(len(data(pg).get('adjustments', {})) == 0 and 'No stock losses' in pg.locator('#money-body').inner_text(), 'Clear all removes every loss figure for the month')
    check({i['name']: i['stock'] for i in data(pg)['items'].values()} == stock_before, 'clearing losses leaves stock as it is')
    go('#/money?tab=report')
    check('Stock losses' in pg.locator('#money-body').inner_text(), 'profit report still opens after clearing')
    # --- Import an order from a supplier's file; pieces per carton filled in on arrival
    before = {n: item(pg, n)['stock'] for n in ('Chalk', 'Bar soap', 'Pens blue', 'Sugar 1kg')}
    order_csv = ('No,Item,Quantity,Price (TSh)\n'
                 '1,Chalk,1 carton,27000\n'
                 '2,Bar Soap,2 box,48000\n'
                 '3,Blue Pens,1 dozen,2400\n'
                 '4,Sugar 1kg,10 pcs,32000\n'
                 '5,Sugar 1kg,1 bag (25 pcs),75000\n'
                 '6,Battery AAA,Hizi sina,\n'
                 '7,Highlighter,1 dozen,8000\n'
                 ',TOTAL,,192400\n')
    go('#/orders?tab=pos'); pg.click('[data-act=import-po]'); pg.wait_for_timeout(250)
    dlg().locator('input[type=file]').set_input_files(files=[{'name': 'order.csv', 'mimeType': 'text/csv', 'buffer': order_csv.encode()}])
    pg.wait_for_timeout(400)
    io = dlg().locator('#io-body').inner_text()
    check('192,400' in io and 'matches the file total' in io and '1 not available' in io, 'order file read: total matches, Battery AAA not available')
    picks = {dlg().locator('.io-line[data-i]').nth(i).locator('.io-src b').inner_text(): dlg().locator('.io-line[data-i]').nth(i).locator('.io-pick option:checked').inner_text() for i in range(dlg().locator('.io-line[data-i]').count())}
    print('   picks:', picks)
    check(picks.get('Chalk') == 'Chalk' and picks.get('Bar Soap') == 'Bar soap' and picks.get('Blue Pens') == 'Pens blue' and 'Create new item' in picks.get('Highlighter', ''), 'lines matched to your items; Highlighter offered as a new item')
    pg.screenshot(path=OUT + 'import-order.png')
    submit('Create draft order'); pg.wait_for_timeout(500)
    ipo = next(p for p in pos_() if p.get('imported') or any(l.get('srcName') == 'Bar Soap' for l in p['lines']))
    check(len(ipo['lines']) == 6 and ipo['total'] == 192400 and ipo['status'] == 'draft', f"draft order: 6 lines (sugar twice), total {ipo['total']:,}")
    hl = item(pg, 'Highlighter')
    check(hl['buyUnit'] == 'dozen' and hl['packSize'] == 12 and hl['variablePrice'] is True, 'new item created, bought by the dozen')
    check('Blue Pens' in json.dumps(data(pg)['meta']['settings'].get('orderAliases', {})) or 'blue pens' in json.dumps(data(pg)['meta']['settings'].get('orderAliases', {})), 'supplier names remembered for next time')
    dlg().locator('[data-print]').click(); pg.wait_for_timeout(300)
    ptxt = pg.locator('#print-root .doc').inner_text()
    check('Carton' in ptxt and '27,000' in ptxt and '192,400' in ptxt, 'purchase order shows 1 carton of chalk at 27,000 and the total')
    pg.locator('[data-doc-close]').click(); pg.wait_for_timeout(150)
    dlg().locator('[data-order]').click(); pg.wait_for_timeout(300)
    go('#/stock'); pg.click('[data-f=incoming]'); pg.wait_for_timeout(200)
    check('Chalk 1 carton' in pg.locator('[data-incoming]', has_text=ipo['no']).inner_text(), 'Incoming shows Chalk 1 carton')
    pg.locator('[data-incoming]', has_text=ipo['no']).locator('[data-recv]').click(); pg.wait_for_timeout(300)
    rc = dlg().locator('tr[data-idx]', has_text='Chalk')
    check(rc.locator('.rv-per').input_value() == '' and dlg().locator('tr[data-idx]', has_text='Bar soap').locator('.rv-per').input_value() == '24', 'pieces per carton empty for chalk, known for soap (24 per box)')
    submit('Receive into stock'); pg.wait_for_timeout(300)
    check(dlg().count() == 1 and 'pieces' in pg.locator('.toast').last.inner_text(), 'receiving asks for the pieces in one carton first')
    rc.locator('.rv-per').fill('100'); rc.locator('.rv-per').dispatch_event('input')
    check('100 pcs' in rc.locator('.rv-pcs').inner_text(), 'shows = 100 pcs into stock')
    pg.screenshot(path=OUT + 'receive-import.png')
    submit('Receive into stock'); pg.wait_for_timeout(500)
    after = {n: item(pg, n)['stock'] for n in before}
    check(after['Chalk'] == before['Chalk'] + 100 and after['Bar soap'] == before['Bar soap'] + 48 and after['Pens blue'] == before['Pens blue'] + 12 and after['Sugar 1kg'] == before['Sugar 1kg'] + 35,
          f"stock: chalk +100, soap +48, pens +12, sugar +10 +25 ({before} -> {after})")
    check(item(pg, 'Highlighter')['stock'] == 12, 'new item: 1 dozen highlighters = 12')
    ch = item(pg, 'Chalk')
    check(ch['buyUnit'] == 'carton' and ch['packSize'] == 100 and abs(ch['lastCost'] - 270) < 0.01, 'chalk now remembered as carton of 100 at TSh 270 each')
    ipo = next(p for p in pos_() if p['no'] == ipo['no'])
    check(ipo['status'] == 'received', 'imported order fully received')
    pg.click('[data-f=all]')

    # --- Change history and Undo
    def open_history():
        go('#/settings'); pg.click('[data-act=changes]'); pg.wait_for_timeout(300)
    def undo_row(text):
        dlg().locator('.ch-rows li', has_text=text).first.locator('[data-undo]').click(); pg.wait_for_timeout(250)
        dlg().get_by_role('button', name='Undo', exact=True).click(); pg.wait_for_timeout(600)
        if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(200)
    open_history()
    htxt = dlg().inner_text()
    check(f"Received delivery for {ipo['no']}" in htxt and f"Imported order {ipo['no']}" in htxt, 'Change history lists the import and the delivery')
    pg.screenshot(path=OUT + 'history.png')
    undo_row(f"Received delivery for {ipo['no']}")
    back = {n: item(pg, n)['stock'] for n in before}
    ipo2 = next(p for p in pos_() if p['no'] == ipo['no'])
    check(back == before and item(pg, 'Highlighter')['stock'] == 0, f'undo delivery: stock back to before ({back})')
    check(ipo2['status'] == 'ordered' and all(not l.get('received') for l in ipo2['lines']), 'and the order is back to Ordered, nothing received')
    check(not any(p.get('poNo') == ipo['no'] for p in data(pg)['purchases'].values()), 'and the delivery record is gone')
    check(item(pg, 'Chalk').get('packSize') != 100, 'and chalk no longer remembers a carton of 100')
    open_history()
    check('undone' in dlg().locator('.ch-rows li', has_text=f"Received delivery for {ipo['no']}").first.inner_text(), 'history shows the delivery as undone')
    undo_row(f"Imported order {ipo['no']}")
    check(not any(p['no'] == ipo['no'] for p in pos_()) and not any(i['name'] == 'Highlighter' for i in data(pg)['items'].values()), 'undo import: draft order and the new item are gone')
    # stock adjustment, then a sale, then undo the adjustment: the sale stays
    rice0 = item(pg, 'Rice')['stock']
    go('#/stock'); pg.locator('#stock-list tr', has=pg.locator('b:text-is("Rice")')).click(); pg.wait_for_timeout(250)
    dlg().locator('[data-adjust]').click(); pg.wait_for_timeout(250)
    dlg().locator('label.chip', has_text='Add').click(); dlg().locator('[name=qty]').fill('5'); dlg().locator('[name=reason]').select_option('Found')
    dlg().get_by_role('button', name='Save').click(); pg.wait_for_timeout(400)
    check(pg.locator('.toast-act', has_text='Undo').count() == 1, 'the message after an adjustment offers Undo')
    pg.screenshot(path=OUT + 'toast-undo.png')
    pg.evaluate("import('/js/store.js').then(({ store }) => { const r = store.data.items.find((i) => i.name === 'Rice'); store.recordSale({ lines: [{ itemId: r.id, qty: 1, price: r.price }] }); })")
    pg.wait_for_timeout(400)
    check(item(pg, 'Rice')['stock'] == rice0 + 4, 'adjust +5 then sell 1')
    open_history(); undo_row('Stock adjusted: Rice +5')
    check(item(pg, 'Rice')['stock'] == rice0 - 1, f"undo the +5: rice {rice0} + 5 − 1 − 5 = {rice0 - 1} (the sale is kept)")

    # --- Pay out from the till and close the day
    go('#/home')
    check(pg.locator('.day-card').count() == 1 and pg.locator('.day-card [data-act=dayclose]').count() == 0, "Home shows Today's money, without a separate Close the day")
    pg.evaluate("import('/js/store.js').then(({ store }) => store.openShift(10000))"); pg.wait_for_timeout(300)
    pg.locator('.day-card [data-act=payout]').click(); pg.wait_for_timeout(250)
    dlg().locator('[name=amount]').fill('3000'); dlg().locator('label.chip', has_text='Food').click(); dlg().locator('[name=note]').fill('lunch for 2 staff')
    submit('Save pay-out'); pg.wait_for_timeout(400)
    po_x = [x for x in data(pg)['expenses'].values() if x.get('payout')]
    check(len(po_x) == 1 and po_x[0]['amount'] == 3000 and po_x[0]['paidFrom'] == 'Cash' and po_x[0]['category'] == 'Food', 'pay-out saved as a Food expense paid from Cash')
    cash_exp = pg.evaluate("import('/js/store.js').then(({ store }) => store.shiftFigures(store.myOpenShift()).expected)")
    check(cash_exp == 10000 - 3000, f'second shift of the day: opening 10,000 − 3,000 pay-out = {cash_exp:,} (earlier sales belong to the first shift)')
    pg.evaluate("import('/js/views/sell.js').then((m) => m.openCloseShift())"); pg.wait_for_timeout(400); pin('2468')
    dlg().locator('tr[data-m="Cash"] .dc-count').fill(str(cash_exp - 2000)); dlg().locator('tr[data-m="Cash"] .dc-count').dispatch_event('input')
    check('Short' in dlg().locator('tr[data-m="Cash"] .dc-diff').inner_text(), 'counting 2,000 less shows Short')
    dlg().locator('[name=takenOut]').fill('1000'); dlg().locator('[name=takenOut]').dispatch_event('input')
    pg.screenshot(path=OUT + 'dayclose.png')
    submit('Close shift'); pg.wait_for_timeout(500)
    rec = sorted(data(pg).get('dayclose', {}).values(), key=lambda x: x['closedAt'])
    check(len(rec) == 2 and rec[-1]['totalDiff'] == -2000 and rec[-1]['leftInDrawer'] == cash_exp - 3000 and rec[-1]['payoutTotal'] == 3000, f"shift closed with the day: short 2,000, left in drawer {cash_exp - 3000:,}")
    check('Left in the drawer' in dlg().inner_text(), 'closing summary opens (print / WhatsApp)')
    dlg().locator('[data-wa]').click(); pg.wait_for_timeout(200)
    check('END%20OF%20DAY' in pg.evaluate('window.__opened')[-1], 'end-of-day summary shared on WhatsApp')
    if dlg().count(): pg.keyboard.press('Escape'); pg.wait_for_timeout(150)
    check('Closed' in pg.locator('.day-card').inner_text(), 'Home shows the day as closed')
    tiles = pg.locator('.kpis').inner_text()
    paid = pg.evaluate("import('/js/store.js').then(({ store }) => { const f = store.dayFigures(); return f.rows.find((r) => r.method === f.cashName).payouts; })")
    check('Paid from the drawer' in tiles and f'{paid:,}' in tiles and 'Other costs today' in tiles, f'expenses split: {paid:,} paid from the drawer, other costs apart')
    go('#/money?tab=days'); pg.wait_for_timeout(300)
    check('Short' in pg.locator('#money-body').inner_text(), 'Money → Days lists the closed day')
    pg.evaluate("import('/js/store.js').then(({ store }) => { const d = new Date(); d.setDate(d.getDate() + 1); const k = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); window.__open2 = store.openingCashFor(k); })"); pg.wait_for_timeout(200)
    check(pg.evaluate('window.__open2') == cash_exp - 3000, "tomorrow starts with the cash left in the drawer")
    # --- Closed by accident: the owner reopens it from Home → Shifts today (from 07:46)
    go('#/home'); pg.wait_for_timeout(300)
    n_dc = len(data(pg)['dayclose'])
    pg.locator('.shifts-card [data-reopen]').last.click(); pg.wait_for_timeout(250)
    dlg().locator('[name=start]').fill('07:46'); submit('Reopen shift'); pg.wait_for_timeout(500)
    ro = pg.evaluate("import('/js/store.js').then(({ store }) => { const s = store.myOpenShift(); return s && { h: new Date(s.ts).getHours(), m: new Date(s.ts).getMinutes(), closed: !!s.closedAt }; })")
    check(ro and ro['h'] == 7 and ro['m'] == 46 and not ro['closed'] and len(data(pg)['dayclose']) == n_dc - 1, f'owner reopened the shift from 07:46 and its day closing was removed ({ro})')
    open_history(); undo_row('Reopened'); pg.wait_for_timeout(300)
    check(len(data(pg)['dayclose']) == n_dc and not pg.evaluate("import('/js/store.js').then(({ store }) => !!store.myOpenShift())"), 'reopening can be undone from Change history')
    go('#/home')

    # --- A service that uses stock: photocopy uses paper
    ream = item(pg, 'Ream A4 Double A')
    ream_id = next(k for k, v in data(pg)['items'].items() if v['name'] == 'Ream A4 Double A')
    go('#/stock?new=1'); pg.wait_for_timeout(250)
    dlg().locator('[name=name]').fill('Copy A4'); dlg().locator('[name=price]').fill('100')
    dlg().locator('summary', has_text='Barcode').click(); dlg().locator('[name=service]').check()
    dlg().locator('[data-add-use]').click()
    dlg().locator('.use-row .use-item').select_option(label='Ream A4 Double A'); dlg().locator('.use-row .use-per input').fill('500'); dlg().locator('.use-row .use-per input').dispatch_event('input')
    pg.screenshot(path=OUT + 'item-uses.png')
    submit('Add item'); pg.wait_for_timeout(300)
    cp = item(pg, 'Copy A4')
    check(cp['service'] is True and cp.get('uses') == [{'itemId': ream_id, 'per': 500}], 'service saved: 1 ream covers 500 copies')
    pg.evaluate("import('/js/store.js').then(({ store }) => { const c = store.data.items.find((i) => i.name === 'Copy A4'); window.__s = store.recordSale({ lines: [{ itemId: c.id, qty: 50, price: 100 }] }); })"); pg.wait_for_timeout(400)
    sale = pg.evaluate('window.__s')
    r1 = item(pg, 'Ream A4 Double A')['stock']
    check(abs(r1 - (ream['stock'] - 0.1)) < 1e-6, f"50 copies take 0.1 ream out of stock ({ream['stock']} -> {r1})")
    check(abs(sale['lines'][0]['cost'] - ream['cost'] / 500) < 0.01 and abs(sale['cogs'] - 50 * ream['cost'] / 500) < 1, f"paper cost counts: {sale['cogs']:,.0f} for 50 copies")
    pg.evaluate("import('/js/store.js').then(({ store }) => store.voidSale(store.data.sales.find((x) => x.id === window.__s.id), 'test'))"); pg.wait_for_timeout(400)
    check(abs(item(pg, 'Ream A4 Double A')['stock'] - ream['stock']) < 1e-6, 'cancelling the sale puts the paper back')

    # --- Shared till: staff unlock with a PIN; sales record who sold
    def add_staff(name, role, pin):
        go('#/settings'); pg.click('[data-act=staff-add]'); pg.wait_for_timeout(250)
        dlg().locator('[name=name]').fill(name); dlg().locator('[name=role]').select_option(role)
        dlg().locator('[name=pin]').fill(pin); dlg().locator('[name=pin2]').fill(pin)
        submit('Save'); pg.wait_for_timeout(500)
    def pin_in(digits):
        for d in digits: pg.locator('#staff-lock [data-d="%s"]' % d).click()
        pg.wait_for_timeout(500)
    add_staff('Juma', 'staff', '1234'); add_staff('Asha', 'manager', '5678')
    staff = data(pg)['meta']['settings'].get('staff', [])
    check(len(staff) == 2 and all(len(x['pin']) == 64 and x['pin'] not in ('1234', '5678') for x in staff), 'two staff saved; PINs stored only as a hash')
    go('#/settings'); pg.locator('#till-on').check(); pg.wait_for_timeout(400)
    check(pg.locator('#staff-lock').is_visible() and 'Who is selling' in pg.locator('#staff-lock').inner_text(), 'shared till on: lock screen asks who is selling')
    pg.locator('#staff-lock [data-staff]', has_text='Juma').click(); pg.wait_for_timeout(200)
    pin_in('1235')
    check('Wrong PIN' in pg.locator('#staff-lock').inner_text(), 'a wrong PIN is refused')
    pg.screenshot(path=OUT + 'staff-lock.png')
    pin_in('1234')
    check(pg.locator('#staff-lock').count() == 0 and pg.locator('#staff-chip').inner_text() == 'Juma', 'right PIN unlocks; the top bar shows Juma')
    # --- Seller must open a shift before anything else
    gate = pg.locator('#shift-gate')
    check(gate.is_visible() and 'Open shift' in gate.inner_text() and 'Juma' in gate.inner_text(), 'Juma (seller) sees only the Open shift screen')
    pg.screenshot(path=OUT + 'shift-gate.png')
    gate.locator('button', has_text='Open shift').click(); pg.wait_for_timeout(200)
    check(gate.is_visible() and 'Type the cash' in gate.inner_text(), 'opening without the cash count is refused')
    gate.locator('[name=cash]').fill('20000'); gate.locator('button', has_text='Open shift').click(); pg.wait_for_timeout(300)
    check(pg.locator('#shift-gate').count() == 1 and dlg().count() == 1 and 'PIN' in dlg().inner_text(), 'Juma must type his PIN to open the shift')
    pin('1234'); pg.wait_for_timeout(200)
    sh = pg.evaluate("import('/js/store.js').then(({ store }) => { const s = store.myOpenShift(); return s && { open: s.openingCash, staff: s.staffId, by: s.byName }; })")
    check(pg.locator('#shift-gate').count() == 0 and sh and sh['open'] == 20000 and sh['by'] == 'Juma', f'shift opened with 20,000 for Juma; the app is unlocked ({sh})')
    # Yesterday's shift left open: close it first
    pg.evaluate("import('/js/store.js').then(({ store }) => { const s = store.myOpenShift(); const t = s.ts - 86400000; const d = new Date(t); const k = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); store.backend.write([{ type: 'merge', col: 'shifts', id: s.id, data: { ts: t, date: k } }]); })"); pg.wait_for_timeout(600)
    check(pg.locator('#shift-gate').is_visible() and 'Close the earlier shift first' in pg.locator('#shift-gate').inner_text(), "a shift left open from yesterday must be closed first")
    pg.screenshot(path=OUT + 'shift-gate-stale.png')
    pg.locator('#shift-gate [data-close-stale]').click(); pg.wait_for_timeout(300); pin('1234')
    dlg().locator('tr[data-m="Cash"] .dc-count').fill('20000'); submit('Close shift'); pg.wait_for_timeout(700)
    stale_dc = [x for x in data(pg)['dayclose'].values() if x.get('day') != pg.evaluate("(() => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); })()")]
    check(len(stale_dc) == 1, "closing yesterday's shift closes yesterday as a day")
    check(pg.locator('#shift-gate').is_visible() and 'Open shift' in pg.locator('#shift-gate').inner_text(), 'after closing it, the Open shift screen comes back')
    pg.locator('#shift-gate [name=cash]').fill('15000'); pg.locator('#shift-gate button', has_text='Open shift').click(); pin('1234'); pg.wait_for_timeout(300)
    check(pg.locator('#shift-gate').count() == 0, "today's shift opened")
    # Evening reminder
    pg.evaluate("import('/js/store.js').then(({ store }) => { store.saveSettings({ closeShiftAt: '23:59' }); })"); pg.wait_for_timeout(400)
    check(pg.locator('#shift-bar').is_hidden(), 'no close-shift reminder before the close time')
    pg.evaluate("import('/js/store.js').then(({ store }) => { store.saveSettings({ closeShiftAt: '00:00' }); })"); pg.wait_for_timeout(400)
    check(pg.locator('#shift-bar').is_visible() and 'close your shift' in pg.locator('#shift-bar').inner_text(), 'after the close time a red bar says close your shift')
    pg.screenshot(path=OUT + 'shift-bar.png')
    pg.locator('#shift-bar button').click(); pg.wait_for_timeout(300); pin('1234')
    check('Should be' in dlg().inner_text(), 'the bar opens the count-the-cash screen (after the PIN)')
    # Pay-out from the drawer is taken off what the shift expects
    exp0 = pg.evaluate("import('/js/store.js').then(({ store }) => store.shiftFigures(store.myOpenShift()).expected)")
    pg.keyboard.press('Escape'); pg.wait_for_timeout(200)
    pg.evaluate("import('/js/store.js').then(({ store }) => store.payout({ amount: 2000, category: 'Food', paidFrom: 'Cash' }))"); pg.wait_for_timeout(400)
    exp1 = pg.evaluate("import('/js/store.js').then(({ store }) => store.shiftFigures(store.myOpenShift()).expected)")
    check(exp1 == exp0 - 2000, f'a 2,000 food pay-out from the drawer lowers the expected cash ({exp0:,} -> {exp1:,})')
    pg.locator('#shift-bar button').click(); pg.wait_for_timeout(300); pin('1234')
    check('pay-outs' in dlg().inner_text(), 'the close screen explains the expected cash, including pay-outs')
    dlg().locator('tr[data-m="Cash"] .dc-count').fill(str(exp1)); submit('Close shift'); pg.wait_for_timeout(700)
    gate = pg.locator('#shift-gate')
    check(gate.is_visible() and 'Shift closed for today' in gate.inner_text(), 'after the evening close the seller sees "Shift closed for today", not a new shift')
    check(dlg().count() == 1 and 'Left in the drawer' in dlg().inner_text(), 'the closing summary shows over the screen (to share on WhatsApp)')
    pg.keyboard.press('Escape'); pg.wait_for_timeout(200)
    pg.screenshot(path=OUT + 'shift-closed.png')
    gate.locator('[data-again]').click(); pg.wait_for_timeout(300)
    check('Open shift' in gate.inner_text() and 'Left in the drawer' in gate.inner_text() and f'{exp1:,}' in gate.inner_text(), f'"Open another shift" shows what was left in the drawer ({exp1:,})')
    pg.screenshot(path=OUT + 'shift-open-last.png')
    gate.locator('[name=cash]').fill(str(exp1)); gate.locator('button', has_text='Open shift').click(); pin('1234'); pg.wait_for_timeout(300)
    check(pg.locator('#shift-gate').count() == 0, 'second shift opened')
    pg.evaluate("import('/js/store.js').then(({ store }) => { store.saveSettings({ closeShiftAt: '23:59' }); })"); pg.wait_for_timeout(400)
    navs = pg.locator('[data-nav]').evaluate_all('els => els.map(e => e.dataset.nav)')
    check('money' not in navs and 'orders' not in navs, f'Juma (seller) gets the seller menu: {navs}')
    pg.evaluate("import('/js/store.js').then(({ store }) => { const r = store.data.items.find((i) => i.name === 'Rice'); window.__js = store.recordSale({ lines: [{ itemId: r.id, qty: 1, price: r.price }] }); })"); pg.wait_for_timeout(300)
    js = pg.evaluate('window.__js')
    check(js['byName'] == 'Juma' and js.get('staffId'), 'the sale records Juma as the seller')
    pg.locator('#staff-chip').click(); pg.wait_for_timeout(300)
    check(pg.locator('#staff-lock').is_visible(), 'tapping the name locks the till to switch staff')
    pg.locator('#staff-lock [data-staff]', has_text='Asha').click(); pg.wait_for_timeout(200); pin_in('5678')
    check(pg.locator('#shift-gate').count() == 0, 'Asha (manager) is not asked to open a shift')
    go('#/home'); pg.wait_for_timeout(300)
    card = pg.locator('.shifts-card').inner_text()
    check('Latest shifts' in card and 'Juma' in card and 'Open' in card, 'Home shows the manager who opened a shift today')
    cs = pg.locator('.shift-now [data-act=close-shift]')
    check(cs.count() == 1 and "Close Juma's shift" in cs.inner_text(), "the manager sees Close Juma's shift (not just Close shift)")
    cs.click(); pg.wait_for_timeout(250)
    check('may still be selling' in dlg().inner_text(), "closing someone else's shift asks first")
    dlg().get_by_role('button', name='Cancel').click(); pg.wait_for_timeout(200)
    check(pg.locator('dialog[open]').count() == 0, 'Cancel leaves the shift open')
    check(pg.locator('.shifts-card .ls-body').first.is_visible() is False, 'each shift is one line until tapped')
    pg.locator('.shifts-card .ls-item > summary').nth(1).click(); pg.wait_for_timeout(200)
    check(pg.locator('.shifts-card .ls-item').nth(1).locator('.ls-body').is_visible() and 'Cash counted' in pg.locator('.shifts-card .ls-item').nth(1).inner_text(), 'tapping a shift shows its money')
    n_items = pg.locator('.shifts-card .ls-li').count()
    if W < 700 and n_items > 3:
        check(pg.locator('.shifts-card .ls-li').nth(3).is_visible() is False and pg.locator('[data-act=more-shifts]').is_visible(), 'phones show 3 shifts, then Show more')
        pg.click('[data-act=more-shifts]'); pg.wait_for_timeout(250)
        check(pg.locator('.shifts-card .ls-li').nth(3).is_visible(), 'Show more shows the rest')
    pg.locator('.shifts-card').screenshot(path=OUT + 'shifts-card.png')
    navs = pg.locator('[data-nav]').evaluate_all('els => els.map(e => e.dataset.nav)')
    check('money' in navs and 'orders' in navs, 'Asha (manager) gets the manager menu')
    go('#/settings'); pg.locator('#till-on').uncheck(); pg.wait_for_timeout(400)
    check(pg.locator('#staff-chip').count() == 0 and pg.locator('#staff-lock').count() == 0, 'shared till off again')

    # --- Full backup and restore from the file
    go('#/home')
    check(pg.locator('.backup-due').count() == 1, 'Home reminds the owner to make a full backup')
    with pg.expect_download() as dl:
        pg.locator('.backup-due [data-act=backup-full]').click()
    bk = json.loads(open(dl.value.path(), encoding='utf-8').read())
    check(len(bk['items']) == len(data(pg)['items']) and len(bk['sales']) >= 1 and 'settings' in bk, f"full backup file: {len(bk['items'])} items, {len(bk['sales'])} sales")
    pg.wait_for_timeout(400)
    check(data(pg)['meta']['settings'].get('lastBackupAt') and pg.locator('.backup-due').count() == 0, 'backup recorded; the reminder goes away')
    rice_price = item(pg, 'Rice')['price']
    pg.evaluate("import('/js/store.js').then(({ store }) => { const r = store.data.items.find((i) => i.name === 'Rice'); store.saveItem({ ...r, price: 1 }); })"); pg.wait_for_timeout(300)
    check(item(pg, 'Rice')['price'] == 1, 'a wrong price was saved (Rice = 1)')
    stock_now = item(pg, 'Rice')['stock']
    go('#/settings'); pg.click('[data-act=restore]'); pg.wait_for_timeout(400)
    dlg().locator('#rs-file').set_input_files(files=[{'name': 'backup.json', 'mimeType': 'application/json', 'buffer': json.dumps(bk).encode()}]); pg.wait_for_timeout(300)
    check('items' in dlg().locator('#rs-pick').inner_text(), 'restore shows what is in the file')
    submit('Restore'); pg.wait_for_timeout(250)
    dlg().get_by_role('button', name='Restore', exact=True).click(); pg.wait_for_timeout(600)
    check(item(pg, 'Rice')['price'] == rice_price and item(pg, 'Rice')['stock'] == stock_now, f'restore puts the price back ({rice_price}) and keeps today\'s stock')

    # --- Goods arrive dearer: review prices
    rice = item(pg, 'Rice')
    go('#/orders?tab=received'); pg.locator('[data-act=receive]').first.click(); pg.wait_for_timeout(300)
    r0 = dlg().locator('.line-row').first
    r0.locator('.li-name').fill('Rice'); r0.locator('.li-name').dispatch_event('change'); r0.locator('.li-qty').fill('10')
    new_cost = round(rice['lastCost'] * 1.25)
    r0.locator('.li-cost').fill(str(new_cost)); r0.locator('.li-cost').dispatch_event('input')
    submit('Add to stock', review=True); pg.wait_for_timeout(900)
    check('Prices to review' in dlg().inner_text() and 'Rice' in dlg().inner_text(), f'receiving rice 25% dearer ({new_cost:,}) opens Prices to review')
    sug = int(dlg().locator('.pr-new').first.input_value())
    check(sug > rice['price'] and sug % 50 == 0, f"suggested price {sug:,} keeps the margin (was {rice['price']:,})")
    pg.screenshot(path=OUT + 'price-review.png')
    submit('Update ticked prices'); pg.wait_for_timeout(400)
    check(item(pg, 'Rice')['price'] == sug, 'price updated after the dearer delivery')


    # --- Dashboard: money position on Home
    go('#/home')
    owed = sum(max(0, c.get('balance', 0)) for c in data(pg)['customers'].values())
    mp = pg.locator('.card', has_text='Money position').inner_text()
    check(f'{owed:,}' in mp and 'You owe suppliers' in mp and 'Stock value' in mp, f'Home shows the money position (customers owe {owed:,})')

    # --- Rename a category from the setup guide in Settings
    go('#/settings'); pg.click('[data-act=setup]'); pg.wait_for_timeout(250)
    for _ in range(3): submit('Save and continue')
    check('Categories' in dlg().inner_text(), 'setup reopens from Settings')
    dlg().locator('[name="cat:Grains"]').fill('Cereals'); submit('Save and continue'); pg.wait_for_timeout(300)
    check(item(pg, 'Rice')['category'] == 'Cereals', 'renaming a category moves its items (Grains → Cereals)')
    pg.keyboard.press('Escape'); pg.wait_for_timeout(150)

    # --- Screens on this size
    for h in ['#/home', '#/sell', '#/stock', '#/orders', '#/money', '#/settings']:
        go(h); pg.wait_for_timeout(300)
        pg.screenshot(path=f"{OUT}{W}-{h[2:]}.png", full_page=True)
        sw = pg.evaluate("document.documentElement.scrollWidth")
        check(sw <= W, f'{h} fits the screen width ({sw}px of {W}px)')

    # --- Offline: app must open with no network
    # --- App lock again: away 5 minutes (or a new open) asks for the PIN; wrong PINs are limited
    pg.evaluate("localStorage.removeItem('shared-till'); sessionStorage.removeItem('till-staff')")
    pg.reload(); pg.wait_for_timeout(1500)
    check(pg.locator('#app-lock').count() == 0, 'a reload a moment later (e.g. a new version) does not ask again')
    pg.evaluate("sessionStorage.setItem('app-unlocked', JSON.stringify({ u: 'this-device', at: Date.now() - 6 * 60000 }))")
    pg.reload(); pg.wait_for_timeout(1500)
    lk = pg.locator('#app-lock')
    check(lk.is_visible() and 'Enter your PIN to open the app' in lk.inner_text(), 'after 5 minutes away the app asks for the PIN again')
    pg.screenshot(path=OUT + 'app-lock.png')
    lock_type('1111'); check('4 tries left' in lk.inner_text(), 'a wrong PIN is refused')
    for _ in range(4): lock_type('1111')
    check('wait' in lk.inner_text() and lk.locator('.pin-pad.off').count() == 1, 'after 5 wrong PINs: wait a minute')
    for c in '2468': lk.locator(f'[data-d="{c}"]').dispatch_event('click')
    pg.wait_for_timeout(300); check(lk.count() == 1, 'no tries while waiting')
    pg.evaluate("localStorage.setItem('pin-wait-until', '0')"); pg.wait_for_timeout(1100)
    lock_type('2468'); check(lk.count() == 0, 'the right PIN opens the app')
    pg.evaluate("sessionStorage.removeItem('app-unlocked')"); pg.evaluate("import('/js/store.js').then(({ store }) => { store.role = 'staff'; store.settings.memberPins = {}; })")
    pg.evaluate("import('/js/views/applock.js').then((m) => m.lockNow())"); pg.wait_for_timeout(300)
    check('No PIN yet' in lk.inner_text() and 'Set PIN' in lk.inner_text() and lk.locator('.pin-pad').count() == 0, 'a seller with no PIN cannot get in: ask the owner')
    pg.evaluate("sessionStorage.setItem('app-unlocked', JSON.stringify({ u: 'this-device', at: Date.now() }))"); pg.reload(); pg.wait_for_timeout(1500)

    # --- Kiswahili never changes what is saved: a pay-out "from Taslimu" is saved as Cash
    pg.evaluate("localStorage.setItem('lang', 'sw')"); pg.reload(); pg.wait_for_timeout(1500)
    pg.evaluate("import('/js/views/dayclose.js').then((m) => m.openPayout())"); pg.wait_for_timeout(400)
    sel = dlg().locator('[name=paidFrom]')
    check('Taslimu' in sel.inner_text() and sel.input_value() == 'Cash', 'in Kiswahili the pay-out shows “Taslimu” but its value stays Cash')
    dlg().locator('[name=amount]').fill('700'); dlg().locator('button.primary').last.click(); pg.wait_for_timeout(500)
    last = max(data(pg)['expenses'].values(), key=lambda e: e['ts'])
    check(last['amount'] == 700 and last['paidFrom'] == 'Cash', f"the pay-out is saved from Cash (got {last['paidFrom']})")
    pg.evaluate("localStorage.removeItem('lang')"); pg.reload(); pg.wait_for_timeout(1500)

    # --- Old pay-outs saved as "Taslimu" are moved back to Cash; closings are worked out again
    r = pg.evaluate("""import('/js/store.js').then(async ({ store }) => {
      const e = Object.values(store.data.expenses).find((x) => x.payout);
      await store.backend.write([{ type: 'merge', col: 'expenses', id: e.id, data: { paidFrom: 'Taslimu' } }]);
      await new Promise((r) => setTimeout(r, 300));
      const n = store.fixTranslatedPayouts();
      await new Promise((r) => setTimeout(r, 300));
      const back = store.data.expenses.find((x) => x.id === e.id).paidFrom;
      const rec = store.data.dayclose.find((d) => d.shiftId);
      const before = rec.rows.find((x) => x.method === 'Cash').counted;
      const k = await store.recalcClosings();
      await new Promise((r) => setTimeout(r, 300));
      const after = store.data.dayclose.find((d) => d.id === rec.id);
      return { n, back, k, kept: after.rows.find((x) => x.method === 'Cash').counted === before, recalc: !!after.recalculatedAt };
    })""")
    check(r['n'] >= 1 and r['back'] == 'Cash', f"old Taslimu pay-outs moved back to Cash ({r['n']})")
    check(r['k'] >= 1 and r['kept'] and r['recalc'], f"all {r['k']} closings worked out again, keeping what was counted")
    r = pg.evaluate("""import('/js/store.js').then(async ({ store }) => {
      const rec = store.data.dayclose.find((d) => d.shiftId);
      const d = await store.saveClosingEdit(rec, { counted: { Cash: 1234 }, takenOut: 200, note: 'fixed by manager' });
      await new Promise((r) => setTimeout(r, 300));
      const sh = store.data.shifts.find((s) => s.id === rec.shiftId);
      const after = store.data.dayclose.find((x) => x.id === rec.id);
      return { cash: after.rows.find((x) => x.method === 'Cash').counted, left: after.leftInDrawer, shiftLeft: sh.leftInDrawer, by: after.editedByName || '', undo: store.lastChange?.label || '' };
    })""")
    check(r['cash'] == 1234 and r['left'] == 1034 and r['shiftLeft'] == 1034 and r['by'] and 'closing' in r['undo'], f"a closing can be corrected: counted 1,234, taken out 200 → left 1,034 ({r})")

    # --- A translated duplicate row ("Taslimu", not counted) never wipes the real Cash count
    r = pg.evaluate("""import('/js/store.js').then(async ({ store }) => {
      const rec = store.data.dayclose.find((d) => d.shiftId);
      const rows = [...rec.rows, { method: 'Taslimu', expected: -500, counted: null, difference: null, sales: 0, payments: 0, payouts: 500 }];
      await store.backend.write([{ type: 'merge', col: 'dayclose', id: rec.id, data: { rows } }]);
      await new Promise((r) => setTimeout(r, 300));
      const before = rec.rows.find((x) => x.method === 'Cash').counted;
      await store.recalcClosings((d) => d.id === rec.id);
      await new Promise((r) => setTimeout(r, 300));
      const after = store.data.dayclose.find((d) => d.id === rec.id);
      return { before, after: after.rows.find((x) => x.method === 'Cash').counted, taslimu: after.rows.some((x) => x.method === 'Taslimu') };
    })""")
    check(r['after'] == r['before'] and not r['taslimu'], f"recalculating keeps the Cash count even with an old Taslimu row ({r})")

    # --- Owners/managers correct a closing on screen
    rec_id = pg.evaluate("import('/js/store.js').then(({ store }) => { const d = store.data.dayclose.find((x) => x.shiftId); import('/js/views/dayclose.js').then((m) => m.showDayClose(d)); return d.id; })")
    pg.wait_for_timeout(400)
    dlg().locator('[data-edit]').click(); pg.wait_for_timeout(500)
    check('Correct the closing' in dlg().inner_text() and dlg().locator('[data-m="Cash"]').count() == 1, 'a closing has Edit; it opens the correction form')
    dlg().locator('[data-m="Cash"]').fill('4800'); dlg().locator('[name=takenOut]').fill('800'); pg.wait_for_timeout(200)
    check('4,000' in dlg().locator('[data-left]').inner_text(), 'left in the drawer updates while typing (4,800 − 800)')
    pg.screenshot(path=OUT + 'closing-edit.png')
    submit('Save the correction'); pg.wait_for_timeout(900)
    rec = data(pg)['dayclose'][rec_id]
    cash = [x for x in rec['rows'] if x['method'] == 'Cash'][0]
    check(cash['counted'] == 4800 and rec['leftInDrawer'] == 4000 and rec.get('editedAt'), 'the correction is saved (counted 4,800, left 4,000)')
    check('Corrected by' in dlg().inner_text(), 'the closing shows who corrected it')
    pg.keyboard.press('Escape'); pg.wait_for_timeout(200)

    # --- Shop location: shifts open and close only within 200 m of the shop
    pg.evaluate("""import('/js/store.js').then(({ store }) => { const sh = store.myOpenShift(); if (sh) store.closeShiftDay(sh, { counted: {} }); store.saveSettings({ geoOn: true, shopLat: -2.5318581, shopLng: 32.9479953, shopRadius: 200 }); })"""); pg.wait_for_timeout(300)
    pg.evaluate("void (window.__fakeGeo = () => Promise.resolve({ lat: -2.5228, lng: 32.9480, acc: 15 }))")  # about 1 km away
    pg.evaluate("import('/js/views/sell.js').then((m) => m.openShiftPanel())"); pg.wait_for_timeout(300)
    dlg().locator('[name=cash]').fill('5000'); dlg().get_by_role('button', name='Open shift').click(); pg.wait_for_timeout(500)
    t = dlg().inner_text()
    check('You are not at the shop' in t and '1.0 km' in t and '200 m' in t, 'opening a shift 1 km from the shop is refused')
    pg.screenshot(path=OUT + 'geo-far.png')
    dlg().get_by_role('button', name='OK').click(); pg.wait_for_timeout(200)
    check(pg.evaluate("import('/js/store.js').then(({ store }) => !store.myOpenShift())"), 'no shift opened from far away')
    pg.evaluate("void (window.__fakeGeo = () => Promise.reject({ code: 1 }))")
    pg.evaluate("import('/js/views/sell.js').then((m) => m.openShiftPanel())"); pg.wait_for_timeout(300)
    dlg().locator('[name=cash]').fill('5000'); dlg().get_by_role('button', name='Open shift').click(); pg.wait_for_timeout(500)
    check('Allow location' in dlg().inner_text() and 'Permissions' in dlg().inner_text(), 'location blocked: says how to allow it')
    pg.evaluate("void (window.__fakeGeo = () => Promise.resolve({ lat: -2.5325, lng: 32.9481, acc: 25 }))")  # about 75 m away
    dlg().get_by_role('button', name='Try again').click(); pg.wait_for_timeout(600)
    pin('2468'); pg.wait_for_timeout(300)
    sh = pg.evaluate("import('/js/store.js').then(({ store }) => store.myOpenShift())")
    check(bool(sh) and sh.get('openGeo', {}).get('d', 999) < 200, f"at the shop (about {sh.get('openGeo', {}).get('d') if sh else '?'} m): the shift opens and records how far")
    pg.evaluate("void (window.__fakeGeo = () => Promise.resolve({ lat: -2.5228, lng: 32.9480, acc: 15 }))")
    pg.evaluate("import('/js/views/dayclose.js').then((m) => m.openCloseShift())"); pg.wait_for_timeout(500)
    check('You are not at the shop' in dlg().inner_text(), 'closing a shift away from the shop is refused')
    dlg().get_by_role('button', name='OK').click(); pg.wait_for_timeout(200)
    go('#/settings'); pg.locator('summary', has_text='Shifts and sellers').click(); pg.wait_for_timeout(200)
    check(pg.locator('[name=geoOn]').is_checked() and pg.locator('[name=shopRadius]').input_value() == '200' and pg.locator('[name=openShiftAt]').input_value() == '07:30', 'Settings shows the shop location, 200 m and opening time 07:30')
    pg.evaluate("void (window.__fakeGeo = () => Promise.resolve({ lat: -2.531900, lng: 32.948000, acc: 10 }))")
    pg.click('[data-geo-here]'); pg.wait_for_timeout(300)
    check(pg.locator('[name=shopLat]').input_value() == '-2.531900', '“Use my position now” fills the shop position')
    pg.evaluate("void (window.__fakeGeo = () => Promise.resolve({ lat: -2.5325, lng: 32.9481, acc: 25 }))")

    # --- Late / On time (Monday to Saturday; Sundays never marked)
    pg.evaluate("import('/js/store.js').then(({ store }) => store.saveSettings({ openShiftAt: '07:30', closeShiftAt: '19:30' }))"); pg.wait_for_timeout(200)
    r = pg.evaluate("""import('/js/views/punctual.js').then((p) => {
      const t = (d, hm) => new Date(`${d}T${hm}:00`).getTime();
      return {
        late: p.lateMins({ id: 'x1', date: '2026-11-23', ts: t('2026-11-23', '07:46') }),
        ontime: p.lateMins({ id: 'x2', date: '2026-11-23', ts: t('2026-11-23', '07:20') }),
        sunday: p.lateMins({ id: 'x3', date: '2026-11-22', ts: t('2026-11-22', '09:00') }),
        early: p.earlyMins({ id: 'x4', date: '2026-11-23', ts: t('2026-11-23', '07:20'), closedAt: t('2026-11-23', '19:00') }),
        text: p.punctualText({ id: 'x5', date: '2026-11-23', ts: t('2026-11-23', '08:45'), closedAt: t('2026-11-23', '19:40') }),
      }; })""")
    check(r['late'] == 16 and r['ontime'] == 0 and r['sunday'] is None, f"opening 07:46 on a Monday = 16 min late, 07:20 = on time, Sunday not marked ({r})")
    check(r['early'] == 30 and r['text'] == 'Late 1 h 15 min', f"closing 19:00 = closed 30 min early; {r['text']}")
    go('#/home'); pg.wait_for_timeout(400)
    sn = pg.locator('.shift-now').inner_text()
    check('72 m from the shop' in sn, 'Home shows how far from the shop the shift was opened')
    check(pg.locator('.shifts-card .pill', has_text='On time').count() + pg.locator('.shifts-card .pill', has_text='Late').count() >= 1 or __import__('datetime').date.today().weekday() == 6, 'Latest shifts mark the first shift of the day Late / On time')

    go('#/home'); pg.wait_for_timeout(1500)
    soap_before = item(pg, 'Bar soap')['stock']
    ctx.set_offline(True)
    pg.reload(); pg.wait_for_timeout(1500)
    check(pg.locator('.hero-figure').count() == 1, 'app opens offline from the cache')
    go('#/sell'); pg.locator('.tile', has_text='Bar soap').click()
    if W < 900: pg.click('#cart-bar'); pg.wait_for_timeout(150)
    pg.click('[data-charge]'); pg.wait_for_timeout(200); submit('Complete sale'); pg.wait_for_timeout(300)
    check(item(pg, 'Bar soap')['stock'] == soap_before - 1, f"a sale works offline (Bar soap {soap_before} → {item(pg, 'Bar soap')['stock']})")
    ctx.set_offline(False)

    if os.environ.get('DUMP'): open(os.environ['DUMP'], 'w').write(json.dumps(data(pg)))
    print('\nConsole errors:', '\n'.join(errs) if errs else 'none')
    if errs: fails.append('console errors')
    if COLLECT:
        import json as _j; _j.dump(sorted(seen_text), open(COLLECT, 'w'), ensure_ascii=False, indent=0)
    b.close()

print(f"\n{'ALL PASSED' if not fails else str(len(fails)) + ' FAILED'}")
sys.exit(1 if fails else 0)
