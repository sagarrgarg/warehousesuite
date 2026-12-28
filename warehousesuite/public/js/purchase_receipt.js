// Accounts view of a Purchase Receipt made on the GRN screen: the bill and what differs from the order.
frappe.ui.form.on("Purchase Receipt", {
	refresh(frm) {
		frm.layout.wrapper.find(".pow-grn-panel").remove();
		if (frm.is_new()) return;
		const name = frm.doc.name;
		frappe
			.call({
				method: "warehousesuite.api.pow_grn.get_receipt_differences",
				args: { purchase_receipt: name },
			})
			.then((r) => {
				if (r.message && frm.doc.name === name) pow_show_grn(frm, r.message);
			});
	},
});

function pow_show_grn(frm, data) {
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	const qty = (v, uom) => `${esc(format_number(v, null, 3).replace(/\.?0+$/, ""))} ${esc(uom)}`;
	const money = (v) => `<span style="white-space:nowrap">${esc(format_currency(v, data.currency))}</span>`;
	const labels = [
		["As ordered", __("as ordered")],
		["Short", __("short")],
		["More", __("more")],
		["Damaged", __("with damage")],
		["Not on order", __("not on order")],
		["Not matched", __("not matched")],
		["Left out", __("left out")],
	];
	const headline = labels
		.filter(([kind]) => data.counts[kind])
		.map(([kind, label]) => `<b>${data.counts[kind]}</b> ${esc(label)}`)
		.join(", ");
	const pill = (text, color) => `<span class="indicator-pill ${color} no-indicator-dot">${esc(text)}</span>`;
	const grn_url = `/app/pow-grn/${encodeURIComponent(data.grn)}`;

	const notes = [];
	if (data.not_matched)
		notes.push(
			`<a href="${grn_url}"><b>${__("{0} line(s) are not matched. Choose the item here.", [data.not_matched])}</b></a>`
		);
	if (data.no_price.length)
		notes.push(`<b class="text-danger">${__("No price in row {0}.", [data.no_price.join(", ")])}</b>`);
	if (data.eway_required && !data.eway_no)
		notes.push(`<b class="text-danger">${__("An e-way bill is compulsory and missing.")}</b>`);
	const gap = data.bill_total - data.receipt_total;
	if (Math.abs(gap) >= 1)
		notes.push(__("The bill is {0} {1} than this receipt.", [money(Math.abs(gap)), gap > 0 ? __("more") : __("less")]));

	const rows = data.lines
		.map(
			(line) => `<tr>
				<td>${esc(__(line.kind))}</td>
				<td>${line.item_code ? `${esc(line.item_name)}<div class="text-muted small">${esc(line.item_code)}</div>` : "–"}</td>
				<td>${esc(line.bill_name) || "–"}${line.matched_by ? `<div class="text-muted small">${esc(line.matched_by)}</div>` : ""}</td>
				<td class="text-right">${line.purchase_order ? qty(line.pending, line.uom) : "–"}</td>
				<td class="text-right">${qty(line.received, line.uom)}${line.damaged ? `<div class="text-danger small">${qty(line.damaged, line.uom)} ${__("damaged")}</div>` : ""}</td>
				<td class="text-right">${line.bill_rate ? money(line.bill_rate) : "–"}</td>
			</tr>`
		)
		.join("");
	const table = rows
		? `<div class="table-responsive" style="max-height:45vh;overflow:auto"><table class="table table-bordered small" style="margin:8px 0 0">
			<thead><tr><th></th><th>${__("Our item")}</th><th>${__("Name on the bill")}</th><th class="text-right">${__("Was pending")}</th>
			<th class="text-right">${__("Received")}</th><th class="text-right">${__("Rate on the bill")}</th></tr></thead><tbody>${rows}</tbody></table></div>`
		: "";
	const html = `<div class="pow-grn-panel form-section card-section" style="padding:12px 15px;border-bottom:1px solid var(--border-color)">
		<div class="section-head" style="padding:0 0 4px">${__("GRN: what the warehouse received")} ${data.no_po ? pill(__("No PO"), "orange") : ""}</div>
		<div>${headline}</div>
		<div>${__("Bill {0} of {1}", [esc(data.bill_no), esc(frappe.datetime.str_to_user(data.bill_date))])}: ${money(data.bill_total)} · ${__("this receipt")}: ${money(data.receipt_total)}</div>
		<div class="text-muted">${data.eway_no ? __("E-way bill {0}", [esc(data.eway_no)]) : data.by_hand ? __("Came by hand or cart") : __("No e-way bill")} ·
			${__("Received by {0}", [esc(data.received_by)])} · <a href="${grn_url}">${esc(data.grn)}</a></div>
		${notes.map((n) => `<div style="margin-top:4px">${n}</div>`).join("")}${table}</div>`;
	frm.layout.wrapper.find(".pow-grn-panel").remove();
	$(html).prependTo(frm.layout.wrapper);
}
