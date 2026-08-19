"""
Frontend Playwright scenario used via mcp_browser_automation for iteration 23.
Scope: login, Business Dashboard authoritative population KPIs/RTO cards,
Meta expired-token reconnect banner + preserved metrics, Shiprocket masked token/
population line, Financial Dashboard CPA/AOV regression. No sync/reconnect/rotate
actions are clicked.

Result from executed browser run: PASS.
"""

# The executed script used data-testid selectors:
# login-email-input, login-password-input, login-submit-button
# nav-dashboard, kpi-total_orders, kpi-rto_rate, kpi-aov, kpi-delivered_pct,
# rto-total-orders, rto-rate, rc-rate, rc-count
# nav-meta, meta-reauth-banner, meta-reauth-token, meta-reconnect-btn,
# meta-connected-card, meta-truth-card
# nav-shiprocket, sr-population-line, sr-webhook-token-masked, sr-rotate-token
# nav-finance, fin-orders, fin-cpa, fin-aov, fin-netprofit

EXPECTED = {
    "business_dashboard": {
        "kpi-total_orders": "781",
        "kpi-rto_rate": "21.3%",
        "kpi-aov": "₹940",
        "kpi-delivered_pct": "67.1%",
        "rto-total-orders": "781",
        "rto-rate": "21.3%",
        "rc-rate": "21.3%",
        "rc-count": "166",
    },
    "meta_ads": {
        "meta-reauth-banner": "Reconnect Meta required",
        "meta-connected-card": "227 records",
        "meta-truth-card": "Shiprocket orders 781 / ₹7,33,934 / ₹245.85 / 3.82x",
    },
    "shiprocket": {
        "sr-population-line": "957 shipments · 373 Shopify-matched · 584 unmatched",
        "sr-webhook-token-masked": "contains bullet masking; raw token not displayed",
        "sr-rotate-token": "visible",
    },
    "financial_dashboard": {
        "fin-orders": "781",
        "fin-cpa": "₹208",
        "fin-aov": "₹940",
        "fin-netprofit": "₹2,34,065",
    },
}