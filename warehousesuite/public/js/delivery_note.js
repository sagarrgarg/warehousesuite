// Accounts view of a Delivery Note made on the Dispatch screen: only what differs from the order.
frappe.ui.form.on("Delivery Note", {
	refresh(frm) {
		frm.layout.wrapper.find(".pow-dispatch-panel").remove();
		if (frm.is_new()) return;
		const name = frm.doc.name;
		frappe
			.call({
				method: "warehousesuite.api.pow_dispatch.get_delivery_note_differences",
				args: { delivery_note: name },
			})
			.then((r) => {
				if (r.message && frm.doc.name === name) pow_show_dispatch(frm, r.message);
			});
	},
});

function pow_show_dispatch(frm, data) {
	const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
	const qty = (v, uom) => `${esc(format_number(v, null, 3).replace(/\.?0+$/, ""))} ${esc(uom)}`;
	const money = (v) => esc(format_currency(v, data.currency));
	const labels = [
		["As ordered", __("as ordered")],
		["Less", __("less")],
		["More", __("more")],
		["Changed", __("changed")],
		["Not loaded", __("not loaded")],
		["Extra", __("extra")],
		["Added", __("added by accounts")],
		["Removed", __("removed by accounts")],
	];
	const always = ["As ordered", "Less", "More", "Changed", "Extra"];
	const headline = labels
		.filter(([kind]) => always.includes(kind) || data.counts[kind])
		.map(([kind, label]) => `<b>${data.counts[kind] || 0}</b> ${esc(label)}`)
		.join(", ");

	const rows = data.lines
		.map((line) => {
			const loaded = [];
			if (line.loaded) loaded.push(qty(line.loaded, line.uom));
			for (const other of line.others) {
				const discount = other.discount ? `, ${esc(format_number(other.discount, null, 2))}% ${__("discount")}` : "";
				loaded.push(
					`${qty(other.qty, other.uom)} <b>${esc(other.item_name)}</b>` +
						`<div class="text-muted small">${esc(other.item_code)} · ${money(other.rate)}${discount}</div>`
				);
			}
			const no_price = line.no_price
				? ` <span class="indicator-pill red no-indicator-dot">${__("No price")}</span>`
				: "";
			const closed = line.closed
				? `<div class="text-muted small">${qty(line.closed, line.uom)} ${__("will not stay pending")}</div>`
				: "";
			return `<tr>
				<td>${esc(__(line.kind))}</td>
				<td>${line.item_code ? `${esc(line.item_name)}<div class="text-muted small">${esc(line.item_code)}</div>` : "–"}</td>
				<td class="text-right">${line.item_code ? qty(line.ordered, line.uom) : "–"}${closed}</td>
				<td>${loaded.join("<br>") || __("nothing")}${no_price}</td>
				<td class="text-right" style="white-space:nowrap">${money(line.before)}</td>
				<td class="text-right" style="white-space:nowrap">${money(line.after)}</td>
			</tr>`;
		})
		.join("");

	const table = rows
		? `<div class="table-responsive" style="max-height:45vh;overflow:auto"><table class="table table-bordered small" style="margin:8px 0 0">
			<thead><tr><th></th><th>${__("Ordered item")}</th><th class="text-right">${__("Was pending")}</th>
			<th>${__("Loaded")}</th><th class="text-right">${__("Before")}</th><th class="text-right">${__("Now")}</th></tr></thead>
			<tbody>${rows}</tbody></table></div>`
		: "";
	const warning = data.no_price
		? `<div class="text-danger" style="margin-top:4px"><b>${__("{0} line(s) have no price. Enter the rate before submitting.", [data.no_price])}</b></div>`
		: "";
	const rest =
		data.rest === "Close the rest"
			? __("The rest of these lines is closed when you submit.")
			: __("What was loaded less stays pending. Changed items do not.");

	// Above the tabs: the form's dashboard sits in the Connections tab, where nobody would see it.
	const html = `<div class="pow-dispatch-panel form-section card-section" style="padding:12px 15px;border-bottom:1px solid var(--border-color)">
		<div class="section-head" style="padding:0 0 4px">${__("Dispatch: what differs from the order")}</div>
		<div>${headline}</div>
		<div>${__("Value before tax")}: ${money(data.before)} → <b>${money(data.after)}</b></div>
		<div class="text-muted">${esc(rest)} ${__("Loaded by {0}", [esc(data.loaded_by)])} ·
			<a href="/app/pow-dispatch/${encodeURIComponent(data.dispatch)}">${esc(data.dispatch)}</a></div>
		${warning}${table}</div>`;
	frm.layout.wrapper.find(".pow-dispatch-panel").remove();
	$(html).prependTo(frm.layout.wrapper);
}
