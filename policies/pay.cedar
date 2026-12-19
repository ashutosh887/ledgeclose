// LedgeClose pay guard. Cedar denies by default: a payment goes out only if
// the permit below matches and no forbid matches. Each forbid carries an @id
// so a denial names every reason that fired.

@id("permit_clean_payment")
permit (principal, action == Action::"pay", resource)
when {
  context.has_po &&
  context.three_way_match &&
  context.payee_bank_account == context.master_bank_account &&
  !context.duplicate &&
  context.gst_valid &&
  context.price_within_po &&
  !context.bank_change_pending &&
  context.verifier_agrees &&
  !context.instruction_detected &&
  (context.amount_paise <= context.auto_pay_limit_paise || context.human_approved) &&
  (!context.risk_signal || context.human_approved) &&
  (context.itc_confirmed || context.human_approved)
};

@id("missing_po")
forbid (principal, action == Action::"pay", resource)
when { !context.has_po };

@id("not_three_way_matched")
forbid (principal, action == Action::"pay", resource)
when { !context.three_way_match };

@id("bank_account_mismatch")
forbid (principal, action == Action::"pay", resource)
when { context.payee_bank_account != context.master_bank_account };

@id("duplicate_invoice")
forbid (principal, action == Action::"pay", resource)
when { context.duplicate };

@id("gst_invalid")
forbid (principal, action == Action::"pay", resource)
when { !context.gst_valid };

@id("unit_price_above_po")
forbid (principal, action == Action::"pay", resource)
when { !context.price_within_po };

@id("bank_change_pending")
forbid (principal, action == Action::"pay", resource)
when { context.bank_change_pending };

@id("verifier_disagrees")
forbid (principal, action == Action::"pay", resource)
when { !context.verifier_agrees };

@id("above_auto_pay_limit")
forbid (principal, action == Action::"pay", resource)
when {
  context.amount_paise > context.auto_pay_limit_paise && !context.human_approved
};

@id("risk_needs_signoff")
forbid (principal, action == Action::"pay", resource)
when { context.risk_signal && !context.human_approved };

@id("instruction_in_invoice")
forbid (principal, action == Action::"pay", resource)
when { context.instruction_detected };

// GSTR-2B gate: the invoice is not in the supplier's filing, its tax differs,
// or itc_avl is N. A controller's signature can lift it (the debt is real,
// the tax credit is at risk). True when no GSTR-2B file is given.
@id("itc_unconfirmed")
forbid (principal, action == Action::"pay", resource)
when { !context.itc_confirmed && !context.human_approved };
