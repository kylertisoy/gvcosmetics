/* Loaded after the existing store scripts. All reports come from authenticated routes. */
(() => {
  "use strict";
  const pane = document.getElementById("ap-operations"),
    nav = document.getElementById("gv-nav");
  const tabs = {
    sales: "Sales & reviews",
    movement: "Record movement",
    batches: "Batch expiry",
    history: "Stock history",
    fulfillment: "Releases & returns",
  };
  const actions = {
    supplier_receipt: "Receive from supplier",
    bad_stock: "Write off bad stock",
    count_adjustment: "Correct batch count",
    date_correction: "Correct batch dates",
    price_adjustment: "Adjust regular price",
    verify_return: "Verify older return",
  };
  const el = (id) => document.getElementById(id);
  const esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const localDate = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Manila",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
  const today = () => {
    const p = Object.fromEntries(
      localDate.formatToParts(new Date()).map((x) => [x.type, x.value]),
    );
    return p.year + "-" + p.month + "-" + p.day;
  };
  const localTime = new Intl.DateTimeFormat("en-PH", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Manila",
  });
  const labels = {
    created_at: "Recorded (PH)",
    released_at: "Released (PH)",
    delivered_at: "Delivered (PH)",
    product_name: "Product",
    order_number: "Order",
    reference: "Reference",
    before_qty: "Before",
    after_qty: "After",
    delta: "Change",
    old_sale: "Old promo",
    new_sale: "New promo",
    review_count: "Ratings",
    average_stars: "Average stars",
    actor_id: "User ID",
    gross_product_sales: "Gross sales",
    net_product_sales: "Net sales",
    tracking_number: "Tracking no.",
    made: "Manufactured",
    lot: "Batch",
    qty: "Units",
    kind: "Action",
    origin: "First recorded status",
  };
  const format = (k, v) => {
    if (v == null) return "—";
    if (k.endsWith("_at"))
      return localTime.format(
        new Date(/Z$|[+-]\d\d:\d\d$/.test(v) ? v : v + "Z"),
      );
    if (k === "kind") return String(v).replaceAll("_", " ");
    return /price|_sales|_refunds|_sale$/.test(k)
      ? fmtPeso(Number(v))
      : String(v);
  };
  let version = 0,
    current = "sales",
    start = "",
    end = "",
    saving = false;
  const active = (v, t) =>
    v === version &&
    authToken === t &&
    currentUser?.role === "admin" &&
    pane.classList.contains("on");
  function note(message, error = false) {
    const host = el("op-msg");
    if (host) {
      host.className = error ? "error" : "";
      host.textContent = message;
    }
  }
  function totals(list) {
    return (
      '<div class="op-totals">' +
      list
        .map(
          ([k, v]) =>
            "<div><span>" +
            esc(k) +
            "</span><strong>" +
            esc(v) +
            "</strong></div>",
        )
        .join("") +
      "</div>"
    );
  }
  function options(list) {
    return list
      .map(([k, v]) => '<option value="' + esc(k) + '">' + esc(v) + "</option>")
      .join("");
  }
  function section(title, rows, keys, help = "") {
    const box = document.createElement("section");
    const heads = keys.map(
      (k) =>
        labels[k] ||
        k.replaceAll("_", " ").replace(/^./, (s) => s.toUpperCase()),
    );
    box.innerHTML =
      '<div class="op-row"><h3>' +
      esc(title) +
      "</h3>" +
      (rows.length ? '<button type="button">Export CSV</button>' : "") +
      "</div>" +
      (help ? '<p class="op-note">' + esc(help) + "</p>" : "") +
      (rows.length
        ? '<div class="op-scroll" tabindex="0"><table><thead><tr>' +
          heads.map((k) => '<th scope="col">' + esc(k) + "</th>").join("") +
          "</tr></thead><tbody>" +
          rows
            .map(
              (r) =>
                "<tr>" +
                keys
                  .map(
                    (k) =>
                      "<td" +
                      (k === "state" && r.state !== "Fresh"
                        ? ' class="op-risk"'
                        : "") +
                      ">" +
                      esc(format(k, r[k])) +
                      "</td>",
                  )
                  .join("") +
                "</tr>",
            )
            .join("") +
          "</tbody></table></div>"
        : '<p class="op-note">No matching records.</p>');
    if (rows.length)
      box.querySelector("button").onclick = () =>
        downloadCSV(
          title.toLowerCase().replaceAll(" ", "-") + ".csv",
          heads,
          rows.map((r) =>
            keys.map((k) => (k.endsWith("_at") ? format(k, r[k]) : r[k])),
          ),
        );
    el("op-output").append(box);
    return box;
  }
  function renderSales(d) {
    el("op-output").innerHTML = totals([
      ["Gross product sales", fmtPeso(d.gross)],
      ["Completed refunds", fmtPeso(d.refunds)],
      ["Net product sales", fmtPeso(d.net)],
      [
        "Repeat buyers",
        d.buyers ? ((100 * d.repeat_buyers) / d.buyers).toFixed(1) + "%" : "—",
      ],
    ]);
    section(
      "Top products by net units",
      d.top_units,
      ["product", "gross_units", "net_units", "gross_sales"],
      "Net units exclude returned units on completed refunds.",
    );
    section(
      "Most reviewed products",
      d.top_reviewed,
      ["product", "review_count", "average_stars"],
      "Ranked by product rating count within the period. Average stars break ties.",
    );
    section("Sales by order", d.sales, [
      "order_number",
      "placed",
      "gross_product_sales",
      "completed_refunds",
      "net_product_sales",
    ]);
  }
  function renderBatches(d) {
    const sum = (state) =>
      d.batches
        .filter((b) => !state || b.state === state)
        .reduce((s, b) => s + b.quantity, 0);
    el("op-output").innerHTML = totals([
      ["Stock on hand", sum()],
      ["Due within 30 days", sum("Near expiry")],
      ["Expired units", sum("Expired")],
      ["Missing expiry", sum("No date")],
    ]);
    if (d.holds.length)
      section(
        "Awaiting batch inspection",
        d.holds,
        ["product", "reference", "quantity", "refund_id"],
        "These older items are excluded from available stock. Use Verify older return after physical inspection.",
      );
    section(
      "Batch expiry",
      d.batches,
      [
        "product",
        "lot",
        "quantity",
        "state",
        "expiry",
        "made",
        "supplier",
        "reference",
      ],
      "Earliest expiry first. Remove expired stock and check missing dates before selling.",
    );
  }
  function movement(d, pid, action) {
    const out = el("op-output");
    if (!d.products.length) {
      out.textContent = "Create a product first.";
      return;
    }
    out.innerHTML = `<section><form id="op-record">
    <label>Product<select name="product_id" required>${options(d.products.map((p) => [p.id, p.name + " · " + p.stock + " units"]))}</select></label>
    <label>Action<select name="kind">${options(Object.entries(actions))}</select></label>
    <label>Supplier<input name="supplier" maxlength="160"></label>
    <label>Batch number<input name="lot" maxlength="100"></label>
    <label>Batch<select name="batch_id"></select></label>
    <label>Return for inspection<select name="hold_id"></select></label>
    <label><span id="op-qty">Quantity in units</span><input name="quantity" type="number" min="1" max="1000000" step="1"></label>
    <label>New regular price (₱)<input name="new_price" type="number" min="0.01" step="0.01"></label>
    <label>Manufacturing date (optional)<input name="made" type="date"></label>
    <label>Expiry date<input name="expiry" type="date"></label>
    <label>Receipt or reference number<input name="reference" maxlength="100"></label>
    <label>Reason<input name="reason" maxlength="250"></label>
    <div class="wide op-row"><p id="op-context"></p><button class="primary" type="submit">Save movement</button></div></form></section>`;
    const f = el("op-record"),
      a = f.elements,
      btn = f.querySelector("button");
    if (pid) a.product_id.value = pid;
    if (action) a.kind.value = action;
    const fields = {
      supplier_receipt: ["supplier", "lot", "quantity", "made", "expiry"],
      bad_stock: ["batch_id", "quantity"],
      price_adjustment: ["new_price"],
      count_adjustment: ["batch_id", "quantity"],
      date_correction: ["batch_id", "made", "expiry"],
      verify_return: ["hold_id", "lot", "made", "expiry"],
    };
    let previous = "",
      requestId;
    function dates() {
      const b = d.batches.find((x) => x.id === Number(a.batch_id.value));
      if (a.kind.value === "date_correction" && b) {
        a.made.value = b.made || "";
        a.expiry.value = b.expiry || "";
      }
      if (a.kind.value === "count_adjustment" && b)
        a.quantity.value = b.quantity;
      if (a.kind.value === "bad_stock") a.quantity.max = b ? b.quantity : 0;
    }
    function change() {
      const k = a.kind.value,
        p = d.products.find((p) => p.id === Number(a.product_id.value));
      if (!p) return;
      const visible = [
        "product_id",
        "kind",
        "reason",
        "reference",
        ...fields[k],
      ];
      for (const input of f.querySelectorAll("input,select")) {
        input.disabled = !visible.includes(input.name);
        input.closest("label").hidden = input.disabled;
        input.required = !input.disabled && input.name !== "made";
        if (input.tagName === "INPUT") input.value = "";
      }
      const b = d.batches.filter((x) => x.product_id === p.id),
        h = d.holds.filter((x) => x.product_id === p.id);
      a.batch_id.innerHTML = options(
        b.map((x) => [
          x.id,
          x.lot + " · " + x.quantity + " units · " + (x.expiry || "No date"),
        ]),
      );
      a.hold_id.innerHTML = options(
        h.map((x) => [x.id, x.reference + " · " + x.quantity + " units"]),
      );
      a.quantity.min = k === "count_adjustment" ? 0 : 1;
      a.quantity.max = 1000000;
      el("op-qty").textContent =
        k === "count_adjustment"
          ? "New physical count for this batch"
          : "Quantity in units";
      btn.disabled =
        (!a.batch_id.disabled && !b.length) ||
        (!a.hold_id.disabled && !h.length);
      el("op-context").textContent = btn.disabled
        ? k === "verify_return"
          ? "No returns awaiting inspection."
          : "No available batch for this product."
        : "Current stock · " +
          p.stock +
          " units  /  Regular price · " +
          fmtPeso(p.price);
      dates();
    }
    a.kind.onchange = a.product_id.onchange = change;
    a.batch_id.onchange = dates;
    change();
    f.onsubmit = async (event) => {
      event.preventDefault();
      if (saving || currentUser?.role !== "admin") return;
      const payload = Object.fromEntries(
        [...new FormData(f)].filter(([, v]) => v !== ""),
      );
      const token = authToken,
        v = version;
      if (payload.kind === "count_adjustment")
        payload.expected_qty = d.batches.find(
          (b) => b.id === Number(payload.batch_id),
        ).quantity;
      const serialized = JSON.stringify(payload);
      if (previous !== serialized) {
        requestId = crypto.randomUUID();
        previous = serialized;
      }
      payload.request_id = requestId;
      const name = d.products.find(
        (p) => p.id === Number(payload.product_id),
      ).name;
      if (
        !confirm(
          actions[payload.kind] +
            " · " +
            name +
            "\n" +
            (payload.quantity !== undefined
              ? "Units: " + payload.quantity + "\n"
              : "") +
            "Reference: " +
            payload.reference +
            "\nSave this change?",
        )
      )
        return;
      saving = true;
      for (const field of f.elements) field.disabled = true;
      try {
        await apiFetch("/panel-reports/inventory", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        if (token === authToken)
          await loadProducts().catch(() =>
            showToast("Saved. Refresh the product list."),
          );
        if (active(v, token)) {
          await openOperations("history");
          if (token === authToken) showToast("Movement saved.");
        }
      } catch (e) {
        if (active(v, token)) {
          note(e.message, true);
          for (const field of f.elements)
            field.disabled = !!field.closest("label")?.hidden;
        }
      } finally {
        saving = false;
      }
    };
  }
  function history(d, token, v) {
    const keys = [
      "created_at",
      "product_name",
      "kind",
      "lot",
      "before_qty",
      "delta",
      "after_qty",
      "supplier",
      "reference",
      "reason",
      "actor_id",
      "old_price",
      "new_price",
      "old_sale",
      "new_sale",
      "refund_id",
    ];
    const box = section(
      "Stock and price history",
      d.ledger,
      keys,
      "Opening balances represent stock at installation or product creation. Each export covers the records shown.",
    );
    if (d.next_before) {
      const btn = document.createElement("button");
      btn.className = "op-note";
      btn.textContent = "Load older records";
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const older = await apiFetch(
            "/panel-reports/inventory?before=" + d.next_before,
          );
          if (!active(v, token)) return;
          d.ledger.push(...older.ledger);
          d.next_before = older.next_before;
          box.remove();
          history(d, token, v);
        } catch (e) {
          if (active(v, token)) {
            note(e.message, true);
            btn.disabled = false;
          }
        }
      };
      box.append(btn);
    }
  }
  window.clearOperations = () => {
    version++;
    pane.replaceChildren();
    pane.classList.remove("on");
    nav.classList.remove("on");
    start = "";
    end = "";
  };
  window.openOperations = async function (tab = "sales", pid, action) {
    if (currentUser?.role !== "admin" || !Object.hasOwn(tabs, tab)) return;
    const v = ++version,
      token = authToken;
    current = tab;
    document
      .querySelectorAll(".a-panel,.a-item")
      .forEach((x) => x.classList.remove("on"));
    pane.classList.add("on");
    nav.classList.add("on");
    end = end || today();
    start = start || end.slice(0, 7) + "-01";
    pane.innerHTML = `<div class="op-row"><h2>Inventory &amp; Sales</h2><button type="button" id="op-refresh">Refresh</button></div>
  <nav class="op-tabs" aria-label="Inventory and sales">${Object.entries(tabs)
    .map(
      ([k, v]) =>
        '<button type="button" data-section="' +
        k +
        '" aria-pressed="' +
        (k === tab) +
        '">' +
        v +
        "</button>",
    )
    .join("")}</nav>
  <div id="op-tools"></div><div id="op-msg" role="status">Loading records…</div><div id="op-output"></div>`;
    pane
      .querySelectorAll("[data-section]")
      .forEach((b) => (b.onclick = () => openOperations(b.dataset.section)));
    el("op-refresh").onclick = () => openOperations(current, pid, action);
    let endpoint = "inventory";
    if (tab === "sales") {
      el("op-tools").innerHTML =
        `<section><form id="op-sales"><label>From<input type="date" name="start" required value="${start}"></label><label>Through<input type="date" name="end" required value="${end}"></label><button class="primary">Run report</button></form><p class="op-note">Paid, delivered orders by placement date in Philippine time. Completed refunds stay with the original order.</p></section>`;
      el("op-sales").onsubmit = (e) => {
        e.preventDefault();
        const f = new FormData(e.target);
        start = f.get("start");
        end = f.get("end");
        openOperations("sales");
      };
      endpoint = "sales?" + new URLSearchParams({ start, end });
    } else if (tab === "fulfillment") endpoint = "fulfillment";
    try {
      const d = await apiFetch("/panel-reports/" + endpoint);
      if (!active(v, token)) return;
      note("");
      if (tab === "sales") renderSales(d);
      if (tab === "batches") renderBatches(d);
      if (tab === "movement") movement(d, pid, action);
      if (tab === "history") history(d, token, v);
      if (tab === "fulfillment") {
        section(
          "Stock released to customers",
          d.releases,
          [
            "order_number",
            "product_name",
            "quantity",
            "released_at",
            "origin",
            "status",
          ],
          "The first shipped or delivered status records a release. Earlier orders have no verified release time.",
        );
        section(
          "Returns and damaged items",
          d.returns,
          [
            "order_number",
            "product_name",
            "qty",
            "kind",
            "reason",
            "created_at",
            "refund_id",
          ],
          "Return decisions are shown here. Check Batch expiry for any units still awaiting inspection.",
        );
        section("Delivery records", d.deliveries, [
          "order_number",
          "status",
          "rider",
          "tracking_number",
          "delivered_at",
        ]);
      }
    } catch (e) {
      if (active(v, token)) note(e.message, true);
    }
  };
})();
