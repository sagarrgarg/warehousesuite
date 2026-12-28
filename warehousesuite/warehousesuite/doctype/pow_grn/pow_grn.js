frappe.ui.form.on("POW GRN", {
	refresh(frm) {
		frm.set_df_property("lines", "cannot_add_rows", true);
		frm.set_df_property("lines", "cannot_delete_rows", true);
		if (frm.doc.not_matched) {
			frm.set_intro(
				__("{0} line(s) are not matched. Open the line, choose our item and unit, and save. Or tick Leave Out.", [
					frm.doc.not_matched,
				]),
				"orange"
			);
		}
		if (frm.doc.purchase_receipt) {
			frm.add_custom_button(__("Open Purchase Receipt"), () =>
				frappe.set_route("Form", "Purchase Receipt", frm.doc.purchase_receipt)
			);
		}
	},
});
