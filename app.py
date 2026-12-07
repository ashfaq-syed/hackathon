import json
import os
import sqlite3
from functools import wraps
from typing import Any

from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)
from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel, Field
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

# ==============================================================================
# 1. CONFIG & APP SETUP
# ==============================================================================
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
app.config["GEMINI_API_KEY"] = os.getenv("GEMINI_API_KEY", "").strip()
app.config["GEMINI_MODEL"] = "gemini-2.5-flash"
app.config["DATABASE_PATH"] = os.getenv("DATABASE_PATH", "marketmate.db")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


# ==============================================================================
# 2. DATABASE (SQLITE3)
# ==============================================================================
def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(app.config["DATABASE_PATH"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(error=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS business_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            business_name TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            currency TEXT NOT NULL DEFAULT '₹',
            target_audience TEXT NOT NULL DEFAULT '',
            marketing_goals TEXT NOT NULL DEFAULT '',
            preferred_platforms TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            price REAL NOT NULL DEFAULT 0,
            cost_price REAL,
            category_tag TEXT NOT NULL DEFAULT 'General',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS generated_content (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_name TEXT NOT NULL,
            platform TEXT NOT NULL,
            content_type TEXT NOT NULL,
            tone TEXT NOT NULL,
            language_style TEXT NOT NULL,
            instagram_caption TEXT NOT NULL DEFAULT '',
            facebook_post TEXT NOT NULL DEFAULT '',
            ad_copy TEXT NOT NULL DEFAULT '',
            product_description TEXT NOT NULL DEFAULT '',
            hashtags TEXT NOT NULL DEFAULT '',
            whatsapp_promo TEXT NOT NULL DEFAULT '',
            cta_suggestions TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            campaign_name TEXT NOT NULL,
            objective TEXT NOT NULL,
            target_audience TEXT NOT NULL,
            platform TEXT NOT NULL,
            duration_days INTEGER NOT NULL DEFAULT 7,
            content_strategy TEXT NOT NULL DEFAULT '',
            promotional_strategy TEXT NOT NULL DEFAULT '',
            suggested_budget REAL NOT NULL DEFAULT 0,
            expected_kpis_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'Draft',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS customer_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            segment_name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            demographics_interests TEXT NOT NULL DEFAULT '',
            pain_points_needs TEXT NOT NULL DEFAULT '',
            recommended_message TEXT NOT NULL DEFAULT '',
            best_platform TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS promotional_offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            offer_type TEXT NOT NULL,
            headline TEXT NOT NULL,
            offer_details TEXT NOT NULL DEFAULT '',
            discount_value TEXT NOT NULL DEFAULT '',
            margin_protection_note TEXT NOT NULL DEFAULT '',
            why_it_works TEXT NOT NULL DEFAULT '',
            validity_suggestion TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS campaign_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            campaign_id INTEGER,
            impressions INTEGER NOT NULL DEFAULT 0,
            clicks INTEGER NOT NULL DEFAULT 0,
            engagement INTEGER NOT NULL DEFAULT 0,
            conversions INTEGER NOT NULL DEFAULT 0,
            spend REAL NOT NULL DEFAULT 0,
            revenue_generated REAL NOT NULL DEFAULT 0,
            is_demo_data INTEGER NOT NULL DEFAULT 0,
            recorded_date TEXT NOT NULL DEFAULT (date('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (campaign_id) REFERENCES campaigns (id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS ai_recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            performance_summary TEXT NOT NULL DEFAULT '',
            weaknesses_json TEXT NOT NULL DEFAULT '[]',
            content_improvements_json TEXT NOT NULL DEFAULT '[]',
            audience_improvements_json TEXT NOT NULL DEFAULT '[]',
            promo_improvements_json TEXT NOT NULL DEFAULT '[]',
            next_actions_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );
        """
    )
    conn.commit()
    conn.close()


def seed_judge_demo_user(db: sqlite3.Connection) -> int:
    demo_email = "demo@marketmate.ai"
    row = db.execute("SELECT id FROM users WHERE email = ?", (demo_email,)).fetchone()
    if row:
        return row["id"]

    cur = db.execute(
        "INSERT INTO users (full_name, email, password_hash) VALUES (?, ?, ?)",
        ("Ananya Rao", demo_email, generate_password_hash("JudgeDemo#2026")),
    )
    user_id = cur.lastrowid

    db.execute(
        """
        INSERT INTO business_profiles (
            user_id, business_name, category, description, location, currency,
            target_audience, marketing_goals, preferred_platforms
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            "Spice & Crust Artisanal Café",
            "Café/Restaurant",
            "Small-batch sourdough bakery, specialty pour-over coffee, and spiced focaccia melts roasted and baked fresh every morning.",
            "Indiranagar, Bengaluru",
            "₹",
            "Remote workers, startup founders, young professionals, and weekend foodies within 4 km of 100 Feet Road.",
            "Increase weekday morning coffee & breakfast combo footfall and grow repeat WhatsApp pre-orders.",
            "Instagram, WhatsApp Business, Google Business",
        ),
    )

    for p in [
        ("Cardamom Cortado & Sourdough Toast", "Double-shot specialty espresso with house cardamom milk and toasted country sourdough.", 280.0, 75.0, "Morning Combo"),
        ("Peri-Peri Chicken Focaccia Melt", "Warm rosemary focaccia stacked with roasted peri-peri chicken, cheddar, and herb aioli.", 360.0, 115.0, "Savory"),
        ("Cold Brew Concentrate Bottle (250ml)", "18-hour steep Chikmagalur cold brew bottled for home or office refrigerators.", 420.0, 120.0, "Take-Home"),
        ("Jaggery Basque Cheesecake Slice", "Caramelized crust cheesecake sweetened with organic palm jaggery.", 260.0, 82.0, "Dessert"),
    ]:
        db.execute(
            "INSERT INTO products (user_id, name, description, price, cost_price, category_tag) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, *p),
        )

    c1 = db.execute(
        """
        INSERT INTO campaigns (
            user_id, campaign_name, objective, target_audience, platform, duration_days,
            content_strategy, promotional_strategy, suggested_budget, expected_kpis_json, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            "9 AM Indiranagar Workday Fuel Sprint",
            "Drive weekday morning walk-ins and coffee + sourdough orders between 8:30 AM and 11:00 AM.",
            "Bengaluru remote workers & café regulars on Instagram Reels and WhatsApp broadcast.",
            "Instagram & WhatsApp",
            14,
            "Daily 15-second pour-over and crumb-shot Reels paired with morning WhatsApp status drops.",
            "Free extra espresso shot or sourdough butter upgrade on weekday combos before 10:30 AM.",
            4500.0,
            json.dumps({
                "estimated_reach": "14,000 - 22,000 (AI Estimate - Not Guaranteed)",
                "estimated_clicks": "420 - 780",
                "estimated_orders": "65 - 110",
            }),
            "Active",
        ),
    ).lastrowid

    db.execute(
        """
        INSERT INTO campaign_metrics (
            user_id, campaign_id, impressions, clicks, engagement, conversions,
            spend, revenue_generated, is_demo_data, recorded_date
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, c1, 6400, 298, 510, 44, 1850.0, 14960.0, 0, "2026-12-03"),
    )

    db.execute(
        """
        INSERT INTO chat_history (user_id, role, message) VALUES (?, ?, ?), (?, ?, ?)
        """,
        (
            user_id,
            "user",
            "How can I bring more weekday morning customers to Spice & Crust without heavy discounts?",
        ),
        (
            user_id,
            "assistant",
            "Offer a free low-cost add-on—like an extra espresso shot or house fruit compote on your Cardamom Cortado & Sourdough Toast before 10:00 AM—and post a short WhatsApp status at 8:15 AM.",
        ),
    )

    db.commit()
    return user_id


init_db(app.config["DATABASE_PATH"])


# ==============================================================================
# 3. PYDANTIC SCHEMAS & GEMINI SERVICE
# ==============================================================================
class ContentStudioOutput(BaseModel):
    instagram_caption: str
    facebook_post: str
    ad_copy: str
    product_description: str
    hashtags: str
    whatsapp_promo: str
    cta_suggestions: list[str] = Field(..., min_length=3, max_length=3)


class CampaignPlanOutput(BaseModel):
    campaign_name: str
    objective: str
    target_audience: str
    content_strategy: str
    promotional_strategy: str
    suggested_budget: float
    estimated_reach: str
    estimated_clicks: str
    estimated_conversions: str


class BuyerPersona(BaseModel):
    segment_name: str
    description: str
    demographics_interests: str
    pain_points_needs: str
    recommended_message: str
    best_platform: str


class SegmentsOutput(BaseModel):
    segments: list[BuyerPersona] = Field(..., min_length=4, max_length=4)


class PromoOfferItem(BaseModel):
    offer_type: str
    headline: str
    offer_details: str
    discount_value: str
    margin_protection_note: str
    why_it_works: str
    validity_suggestion: str


class OffersOutput(BaseModel):
    offers: list[PromoOfferItem] = Field(..., min_length=6, max_length=6)


class RecommendationsOutput(BaseModel):
    performance_summary: str
    weaknesses: list[str]
    content_improvements: list[str]
    audience_improvements: list[str]
    promo_improvements: list[str]
    next_actions: list[str] = Field(..., min_length=3, max_length=5)


class GeminiServiceError(Exception):
    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _get_client() -> genai.Client:
    api_key = app.config["GEMINI_API_KEY"]
    if not api_key:
        raise GeminiServiceError(
            "GEMINI_API_KEY missing hai. .env file mein apni Gemini API key daal kar app restart karo.",
            status_code=400,
        )
    return genai.Client(api_key=api_key)


def _structured_call(system_instruction: str, prompt: str, schema_cls: type) -> dict[str, Any]:
    client = _get_client()
    try:
        resp = client.models.generate_content(
            model=app.config["GEMINI_MODEL"],
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=schema_cls,
                temperature=0.7,
            ),
        )
        return schema_cls.model_validate_json(resp.text or "").model_dump()
    except APIError as exc:
        code = getattr(exc, "code", 502) or 502
        if code == 429:
            raise GeminiServiceError("Gemini rate limit aa gaya. Thodi der baad try karo.", 429) from exc
        raise GeminiServiceError(f"Gemini API error ({code}): {getattr(exc, 'message', 'Failed')}", 502) from exc
    except Exception as exc:
        raise GeminiServiceError(f"AI response parse nahi ho paya: {exc}", 500) from exc


def _format_context(profile: dict | None, products: list[dict], campaigns: list[dict] | None = None, metrics: list[dict] | None = None) -> str:
    if not profile:
        return "Business Profile: Not yet configured."
    lines = [
        f"Business Name: {profile.get('business_name', '')}",
        f"Category: {profile.get('category', '')}",
        f"Location: {profile.get('location', '')}",
        f"Description: {profile.get('description', '')}",
        f"Target Audience: {profile.get('target_audience', '')}",
        f"Marketing Goals: {profile.get('marketing_goals', '')}",
        f"Preferred Platforms: {profile.get('preferred_platforms', '')}",
    ]
    if products:
        lines.append("Products:\n" + "\n".join(
            f"- {p['name']} (₹{p['price']}, Cost ₹{p['cost_price'] if p.get('cost_price') is not None else 'N/A'}): {p.get('description', '')}"
            for p in products[:12]
        ))
    if campaigns:
        lines.append("Campaigns:\n" + "\n".join(
            f"- {c['campaign_name']} [{c['status']}] on {c['platform']} ({c['duration_days']}d, Budget ₹{c['suggested_budget']})"
            for c in campaigns[:8]
        ))
    if metrics:
        lines.append("Metrics:\n" + "\n".join(
            f"- Imp:{m['impressions']} Clicks:{m['clicks']} Conv:{m['conversions']} Spend:₹{m['spend']} Rev:₹{m['revenue_generated']}"
            for m in metrics[:10]
        ))
    return "\n".join(lines)


# ==============================================================================
# 4. SHARED CSS & BASE HTML TEMPLATE
# ==============================================================================
BASE_CSS = """
:root {
  --sidebar-bg: #0B2522; --sidebar-active: #133834; --sidebar-text: #CBD5E1;
  --accent: #10B981; --primary: #059669; --primary-hover: #047857;
  --canvas-bg: #F8FAFC; --card-bg: #FFFFFF; --border: #E2E8F0;
  --text-main: #0F172A; --text-muted: #64748B;
  --live-bg: #ECFDF5; --live-text: #065F46; --demo-bg: #FEF3C7; --demo-text: #92400E;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: 'Inter', sans-serif; background: var(--canvas-bg); color: var(--text-main); font-size: 0.875rem; line-height: 1.5; }
h1, h2, h3 { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; letter-spacing: -0.015em; }
.tabular-nums { font-variant-numeric: tabular-nums; }
.app-shell { display: flex; min-height: 100vh; }
.sidebar { width: 252px; background: var(--sidebar-bg); color: var(--sidebar-text); display: flex; flex-direction: column; position: fixed; top: 0; bottom: 0; left: 0; z-index: 40; }
.sidebar-brand { padding: 1.1rem 1.2rem; display: flex; align-items: center; gap: 0.6rem; border-bottom: 1px solid rgba(255,255,255,0.08); color: #fff; font-weight: 700; font-size: 1.05rem; text-decoration: none; }
.brand-mark { width: 32px; height: 32px; border-radius: 8px; background: var(--primary); display: grid; place-items: center; color: #fff; }
.sidebar-nav { padding: 0.7rem; display: flex; flex-direction: column; gap: 0.2rem; flex: 1; overflow-y: auto; }
.nav-item { display: flex; align-items: center; gap: 0.65rem; padding: 0.55rem 0.75rem; border-radius: 8px; color: var(--sidebar-text); text-decoration: none; font-weight: 500; }
.nav-item:hover { background: rgba(255,255,255,0.06); color: #fff; }
.nav-item.active { background: var(--sidebar-active); color: #fff; border-left: 3px solid var(--accent); }
.sidebar-footer { padding: 0.85rem 1rem; border-top: 1px solid rgba(255,255,255,0.08); font-size: 0.78rem; color: #94A3B8; }
.main-area { flex: 1; margin-left: 252px; min-width: 0; }
.topbar { position: sticky; top: 0; z-index: 30; background: rgba(255,255,255,0.92); backdrop-filter: blur(8px); border-bottom: 1px solid var(--border); padding: 0.85rem 1.5rem; display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
.page-title { font-size: 1.45rem; font-weight: 700; }
.content-container { padding: 1.5rem; max-width: 1280px; margin: 0 auto; }
.card { background: var(--card-bg); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); padding: 1.2rem; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; }
.grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1rem; }
.grid-4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1rem; }
.kpi-value { font-size: 1.6rem; font-weight: 700; margin: 0.3rem 0; }
.kpi-label { font-size: 0.75rem; color: var(--text-muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }
.badge { display: inline-flex; align-items: center; padding: 0.2rem 0.55rem; border-radius: 999px; font-size: 0.72rem; font-weight: 600; }
.badge-live { background: var(--live-bg); color: var(--live-text); }
.badge-demo { background: var(--demo-bg); color: var(--demo-text); }
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 0.4rem; padding: 0.52rem 0.95rem; border-radius: 8px; font-weight: 600; font-size: 0.84rem; border: 1px solid transparent; cursor: pointer; text-decoration: none; }
.btn-primary { background: var(--primary); color: #fff; }
.btn-primary:hover { background: var(--primary-hover); }
.btn-outline { background: #fff; border-color: var(--border); color: var(--text-main); }
.btn-sm { padding: 0.36rem 0.68rem; font-size: 0.78rem; }
.form-group { margin-bottom: 0.85rem; }
.form-label { display: block; font-weight: 600; font-size: 0.8rem; margin-bottom: 0.3rem; }
.form-control { width: 100%; padding: 0.52rem 0.72rem; border: 1px solid var(--border); border-radius: 8px; font-size: 0.86rem; background: #fff; color: var(--text-main); }
textarea.form-control { min-height: 78px; resize: vertical; }
table { width: 100%; border-collapse: collapse; font-size: 0.83rem; }
th, td { padding: 0.6rem 0.72rem; border-bottom: 1px solid var(--border); text-align: left; }
th { background: var(--canvas-bg); color: var(--text-muted); font-size: 0.74rem; text-transform: uppercase; }
.toast-container { position: fixed; bottom: 1.2rem; right: 1.2rem; z-index: 100; display: flex; flex-direction: column; gap: 0.5rem; }
.toast { background: #0F172A; color: #fff; padding: 0.6rem 0.95rem; border-radius: 8px; font-size: 0.82rem; }
.toast.error { background: #991B1B; }
.auth-wrap { min-height: 100vh; display: grid; place-items: center; padding: 1.5rem; }
.auth-card { width: 100%; max-width: 420px; }
.mobile-btn { display: none; }
@media (max-width: 960px) { .grid-4 { grid-template-columns: repeat(2, 1fr); } .grid-3 { grid-template-columns: 1fr; } }
@media (max-width: 768px) {
  .sidebar { transform: translateX(-100%); transition: transform 0.2s; }
  .sidebar.open { transform: translateX(0); }
  .main-area { margin-left: 0; }
  .mobile-btn { display: inline-flex; }
  .grid-2, .grid-4 { grid-template-columns: 1fr; }
}
"""

SHARED_JS = """
function showToast(msg, isError = false) {
  let c = document.getElementById("toastContainer");
  if (!c) { c = document.createElement("div"); c.id = "toastContainer"; c.className = "toast-container"; document.body.appendChild(c); }
  const d = document.createElement("div"); d.className = "toast" + (isError ? " error" : ""); d.textContent = msg;
  c.appendChild(d); setTimeout(() => d.remove(), 3000);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); } catch {
    const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove();
  }
  showToast("Copied to clipboard!");
}
async function apiRequest(url, options = {}) {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}
function setLoading(btn, on, text = "Working...") {
  if (!btn) return;
  if (on) { btn.dataset.orig = btn.innerHTML; btn.disabled = true; btn.textContent = text; }
  else { btn.disabled = false; if (btn.dataset.orig) btn.innerHTML = btn.dataset.orig; }
}
document.addEventListener("DOMContentLoaded", () => {
  if (window.lucide) window.lucide.createIcons();
  document.getElementById("mobileBtn")?.addEventListener("click", () => document.getElementById("sidebar")?.classList.toggle("open"));
  document.getElementById("seedDemoBtn")?.addEventListener("click", async (e) => {
    setLoading(e.currentTarget, true, "Loading...");
    try { await apiRequest("/api/seed-demo", { method: "POST" }); showToast("Sample Café data loaded!"); location.reload(); }
    catch (err) { showToast(err.message, true); setLoading(e.currentTarget, false); }
  });
});
"""

APP_SHELL_TPL = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{{ page_title }} — MarketMate AI</title>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap" rel="stylesheet" />
  <style>{{ base_css }}</style>
  <script src="https://unpkg.com/lucide@latest"></script>
</head>
<body>
<div class="app-shell">
  <aside id="sidebar" class="sidebar">
    <a href="/dashboard" class="sidebar-brand"><span class="brand-mark"><i data-lucide="sparkles" size="18"></i></span><span>MarketMate AI</span></a>
    <nav class="sidebar-nav">
      {% set links = [
        ('/dashboard', 'layout-dashboard', 'Dashboard', 'dashboard'),
        ('/profile', 'store', 'Business & Catalog', 'profile'),
        ('/content-studio', 'pen-tool', 'AI Content Studio', 'content'),
        ('/campaigns', 'megaphone', 'Campaign Planner', 'campaigns'),
        ('/segments', 'users', 'Customer Segments', 'segments'),
        ('/offers', 'tag', 'Smart Offers', 'offers'),
        ('/analytics', 'bar-chart-3', 'Analytics', 'analytics'),
        ('/recommendations', 'clipboard-check', 'AI Audit & Fixes', 'audit'),
        ('/ai-doctor', 'stethoscope', 'AI Marketing Doctor', 'doctor'),
        ('/business-model', 'briefcase', 'Business Model', 'model')
      ] %}
      {% for href, icon, label, key in links %}
        <a href="{{ href }}" class="nav-item {% if active_nav == key %}active{% endif %}"><i data-lucide="{{ icon }}" size="17"></i><span>{{ label }}</span></a>
      {% endfor %}
    </nav>
    <div class="sidebar-footer">
      <div style="color:#fff;font-weight:600;">{{ g.current_user.full_name }}</div>
      <div style="margin-bottom:0.5rem;">{{ g.current_user.email }}</div>
      <a href="/logout" class="btn btn-outline btn-sm" style="width:100%;">Sign Out</a>
    </div>
  </aside>
  <div class="main-area">
    <header class="topbar">
      <div style="display:flex;align-items:center;gap:0.7rem;">
        <button id="mobileBtn" class="btn btn-outline btn-sm mobile-btn" type="button"><i data-lucide="menu" size="18"></i></button>
        <div>
          <h1 class="page-title">{{ page_title }}</h1>
          <div style="font-size:0.78rem;color:var(--text-muted);">Shop: <strong>{{ g.business_profile.business_name if g.business_profile else 'Not Set' }}</strong></div>
        </div>
      </div>
      <div style="display:flex;gap:0.5rem;">
        <button id="seedDemoBtn" class="btn btn-outline btn-sm" type="button">Load Sample Café Data</button>
        <a href="/content-studio" class="btn btn-primary btn-sm">Generate Copy</a>
      </div>
    </header>
    <main class="content-container">{{ body_html | safe }}</main>
  </div>
</div>
<script>{{ shared_js }}</script>
{{ extra_js | safe }}
</body></html>"""


def render_app_page(active_nav: str, page_title: str, body_html: str, extra_js: str = "", **ctx):
    rendered_body = render_template_string(body_html, **ctx)
    rendered_js = render_template_string(extra_js, **ctx) if extra_js else ""
    return render_template_string(
        APP_SHELL_TPL,
        active_nav=active_nav,
        page_title=page_title,
        body_html=rendered_body,
        extra_js=rendered_js,
        base_css=BASE_CSS,
        shared_js=SHARED_JS,
    )


# ==============================================================================
# 5. AUTH & LANDING ROUTES
# ==============================================================================
def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        uid = session.get("user_id")
        if not uid:
            return redirect(url_for("login"))
        db = get_db()
        user = db.execute("SELECT id, full_name, email FROM users WHERE id = ?", (uid,)).fetchone()
        if not user:
            session.clear()
            return redirect(url_for("login"))
        g.current_user = dict(user)
        g.business_profile = db.execute("SELECT * FROM business_profiles WHERE user_id = ?", (uid,)).fetchone()
        return fn(*args, **kwargs)
    return wrapper


@app.route("/")
def landing():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return render_template_string(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
        <title>MarketMate AI</title><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Plus+Jakarta+Sans:wght@700;800&display=swap" rel="stylesheet"/>
        <style>{{ base_css }}</style><script src="https://unpkg.com/lucide@latest"></script></head><body>
        <header style="background:#fff;border-bottom:1px solid var(--border);padding:0.9rem 1.5rem;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.75rem;">
          <strong style="font-size:1.1rem;display:flex;align-items:center;gap:0.5rem;"><span class="brand-mark"><i data-lucide="sparkles" size="18"></i></span>MarketMate AI</strong>
          <div style="display:flex;gap:0.6rem;"><a href="/login" class="btn btn-outline btn-sm">Login</a><a href="/signup" class="btn btn-primary btn-sm">Start Free</a></div>
        </header>
        <section style="max-width:1040px;margin:2.5rem auto;padding:0 1.25rem;">
          <span class="badge badge-live" style="margin-bottom:0.75rem;">Small Business Growth OS</span>
          <h1 style="font-size:2.2rem;line-height:1.15;margin-bottom:0.8rem;">AI Marketing, Offers, Segments & Analytics for Local Shops</h1>
          <p style="color:var(--text-muted);font-size:1rem;margin-bottom:1.3rem;">Built for cafés, bakeries, boutiques, salons, and local retailers using Flask, SQLite, Chart.js, and Gemini.</p>
          <div style="display:flex;gap:0.75rem;flex-wrap:wrap;margin-bottom:2rem;">
            <a href="/signup" class="btn btn-primary">Create Free Account</a>
            <form method="POST" action="/demo-login"><button class="btn btn-outline" type="submit">Launch Instant Judge Demo</button></form>
          </div>
          <div class="grid-3">
            <div class="card"><h3>7-Format AI Copy</h3><p style="color:var(--text-muted);">Instagram, Facebook, Ads, WhatsApp promos, hashtags, descriptions & CTAs.</p></div>
            <div class="card"><h3>Margin-Safe Offers</h3><p style="color:var(--text-muted);">6 promo archetypes that protect unit margins.</p></div>
            <div class="card"><h3>AI Marketing Doctor</h3><p style="color:var(--text-muted);">Advisor trained on your exact catalog, campaigns & metrics.</p></div>
          </div>
        </section><script>lucide.createIcons();</script></body></html>""",
        base_css=BASE_CSS,
    )


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = (request.form.get("full_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        cpw = request.form.get("confirm_password") or ""
        if not name or not email or len(pw) < 8 or pw != cpw:
            flash("Enter valid name, email, and matching passwords (min 8 chars).", "error")
        else:
            try:
                cur = get_db().execute(
                    "INSERT INTO users (full_name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, generate_password_hash(pw)),
                )
                get_db().commit()
                session["user_id"] = cur.lastrowid
                return redirect(url_for("dashboard"))
            except sqlite3.IntegrityError:
                flash("Email already registered.", "error")
    return render_template_string(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
        <title>Sign Up</title><style>{{ base_css }}</style></head><body><div class="auth-wrap"><div class="card auth-card">
        <h1 style="margin-bottom:0.75rem;">Create Account</h1>
        {% for _, m in get_flashed_messages(with_categories=true) %}<div style="background:#FEF2F2;color:#991B1B;padding:0.55rem;border-radius:8px;margin-bottom:0.75rem;">{{ m }}</div>{% endfor %}
        <form method="POST">
          <div class="form-group"><label class="form-label">Full Name</label><input class="form-control" name="full_name" required/></div>
          <div class="form-group"><label class="form-label">Email</label><input class="form-control" name="email" type="email" required/></div>
          <div class="form-group"><label class="form-label">Password (min 8 chars)</label><input class="form-control" name="password" type="password" minlength="8" required/></div>
          <div class="form-group"><label class="form-label">Confirm Password</label><input class="form-control" name="confirm_password" type="password" minlength="8" required/></div>
          <button class="btn btn-primary" style="width:100%;" type="submit">Sign Up</button>
        </form>
        <div style="margin-top:0.75rem;font-size:0.82rem;"><a href="/login">Already have an account? Login</a></div>
        </div></div></body></html>""",
        base_css=BASE_CSS,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        user = get_db().execute("SELECT id, password_hash FROM users WHERE email = ?", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], pw):
            session["user_id"] = user["id"]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template_string(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
        <title>Login</title><style>{{ base_css }}</style></head><body><div class="auth-wrap"><div class="card auth-card">
        <h1 style="margin-bottom:0.75rem;">Login</h1>
        {% for _, m in get_flashed_messages(with_categories=true) %}<div style="background:#FEF2F2;color:#991B1B;padding:0.55rem;border-radius:8px;margin-bottom:0.75rem;">{{ m }}</div>{% endfor %}
        <form method="POST">
          <div class="form-group"><label class="form-label">Email</label><input class="form-control" name="email" type="email" required/></div>
          <div class="form-group"><label class="form-label">Password</label><input class="form-control" name="password" type="password" required/></div>
          <button class="btn btn-primary" style="width:100%;margin-bottom:0.5rem;" type="submit">Sign In</button>
        </form>
        <form method="POST" action="/demo-login"><button class="btn btn-outline" style="width:100%;margin-bottom:0.75rem;" type="submit">Launch Instant Judge Demo</button></form>
        <div style="display:flex;justify-content:space-between;font-size:0.8rem;"><a href="/forgot-password">Forgot password?</a><a href="/signup">Sign up</a></div>
        </div></div></body></html>""",
        base_css=BASE_CSS,
    )


@app.route("/demo-login", methods=["POST"])
def demo_login():
    uid = seed_judge_demo_user(get_db())
    session["user_id"] = uid
    return redirect(url_for("dashboard"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    noted = (request.form.get("email") or "").strip() if request.method == "POST" else ""
    return render_template_string(
        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/>
        <title>Recovery</title><style>{{ base_css }}</style></head><body><div class="auth-wrap"><div class="card auth-card">
        <h1 style="margin-bottom:0.5rem;">Local Recovery</h1>
        <p style="color:var(--text-muted);margin-bottom:0.9rem;">No automated reset emails are sent in this local SQLite app. Use Launch Instant Judge Demo on the login page or reset via SQLite.</p>
        {% if noted %}<div class="badge badge-demo" style="margin-bottom:0.75rem;">Noted: {{ noted }}</div>{% endif %}
        <form method="POST"><div class="form-group"><input class="form-control" name="email" type="email" placeholder="you@example.com"/></div><button class="btn btn-outline" style="width:100%;margin-bottom:0.5rem;">Note Email</button></form>
        <a href="/login" class="btn btn-primary" style="width:100%;">Back to Login</a></div></div></body></html>""",
        base_css=BASE_CSS, noted=noted,
    )


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing"))


# ==============================================================================
# 6. ALL WORKSPACE PAGES (DASHBOARD + 7 MODULES + AI DOCTOR + BUSINESS MODEL)
# ==============================================================================
@app.route("/dashboard")
@login_required
def dashboard():
    uid = g.current_user["id"]
    db = get_db()
    counts = {
        "campaigns": db.execute("SELECT COUNT(*) AS c FROM campaigns WHERE user_id = ?", (uid,)).fetchone()["c"],
        "content": db.execute("SELECT COUNT(*) AS c FROM generated_content WHERE user_id = ?", (uid,)).fetchone()["c"],
        "segments": db.execute("SELECT COUNT(*) AS c FROM customer_segments WHERE user_id = ?", (uid,)).fetchone()["c"],
    }
    m = db.execute("SELECT COALESCE(SUM(impressions),0) AS imp, COALESCE(SUM(clicks),0) AS clk, COALESCE(SUM(conversions),0) AS conv FROM campaign_metrics WHERE user_id = ?", (uid,)).fetchone()
    ctr = round((m["clk"] / m["imp"]) * 100, 2) if m["imp"] else 0.0
    cvr = round((m["conv"] / m["clk"]) * 100, 2) if m["clk"] else 0.0
    return render_app_page(
        "dashboard",
        "Dashboard Overview",
        """
        <div class="grid-4" style="margin-bottom:1.25rem;">
          <div class="card"><div class="kpi-label">Saved Campaigns</div><div class="kpi-value tabular-nums">{{ counts.campaigns }}</div><a href="/campaigns" style="color:var(--primary);text-decoration:none;font-size:0.8rem;">Open Planner →</a></div>
          <div class="card"><div class="kpi-label">AI Content Suites</div><div class="kpi-value tabular-nums">{{ counts.content }}</div><a href="/content-studio" style="color:var(--primary);text-decoration:none;font-size:0.8rem;">Open Studio →</a></div>
          <div class="card"><div class="kpi-label">Customer Segments</div><div class="kpi-value tabular-nums">{{ counts.segments }}</div><a href="/segments" style="color:var(--primary);text-decoration:none;font-size:0.8rem;">View Segments →</a></div>
          <div class="card"><div class="kpi-label">CTR / Conv. Rate <span class="badge badge-demo">METRICS</span></div><div class="kpi-value tabular-nums">{{ ctr }}% / {{ cvr }}%</div><a href="/analytics" style="color:var(--primary);text-decoration:none;font-size:0.8rem;">Open Analytics →</a></div>
        </div>
        <div class="card">
          <h2 style="margin-bottom:0.5rem;">Quick Launchpad</h2>
          <p style="color:var(--text-muted);margin-bottom:0.9rem;">Configure your shop profile & prices, generate multi-channel copy or margin-safe offers, log campaign results, and ask AI Marketing Doctor.</p>
          <div style="display:flex;gap:0.6rem;flex-wrap:wrap;">
            <a href="/profile" class="btn btn-outline btn-sm">Business & Catalog</a>
            <a href="/offers" class="btn btn-outline btn-sm">Smart Offers</a>
            <a href="/recommendations" class="btn btn-outline btn-sm">AI Audit</a>
            <a href="/ai-doctor" class="btn btn-primary btn-sm">Ask AI Marketing Doctor</a>
          </div>
        </div>
        """,
        counts=counts, ctr=ctr, cvr=cvr,
    )


@app.route("/profile")
@login_required
def profile():
    uid = g.current_user["id"]
    prods = [dict(r) for r in get_db().execute("SELECT * FROM products WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    prof = dict(g.business_profile) if g.business_profile else {}
    return render_app_page(
        "profile",
        "Business Profile & Catalog",
        """
        <div class="grid-2" style="align-items:start;">
          <div class="card">
            <h2 style="margin-bottom:0.8rem;">Shop Profile</h2>
            <form id="profForm">
              <div class="form-group"><label class="form-label">Business Name *</label><input class="form-control" name="business_name" value="{{ prof.get('business_name','') }}" required/></div>
              <div class="grid-2">
                <div class="form-group"><label class="form-label">Category *</label><select class="form-control" name="category">{% for c in ['Café/Restaurant','Retail Shop','Salon/Wellness','Fashion/Boutique','Home Bakery/Cloud Kitchen','Electronics/Services'] %}<option {% if prof.get('category')==c %}selected{% endif %}>{{ c }}</option>{% endfor %}</select></div>
                <div class="form-group"><label class="form-label">Location</label><input class="form-control" name="location" value="{{ prof.get('location','') }}"/></div>
              </div>
              <div class="form-group"><label class="form-label">Description</label><textarea class="form-control" name="description">{{ prof.get('description','') }}</textarea></div>
              <div class="form-group"><label class="form-label">Target Audience</label><input class="form-control" name="target_audience" value="{{ prof.get('target_audience','') }}"/></div>
              <div class="form-group"><label class="form-label">Marketing Goals</label><input class="form-control" name="marketing_goals" value="{{ prof.get('marketing_goals','') }}"/></div>
              <div class="form-group"><label class="form-label">Preferred Platforms</label><input class="form-control" name="preferred_platforms" value="{{ prof.get('preferred_platforms','Instagram, WhatsApp Business') }}"/></div>
              <button class="btn btn-primary" type="submit">Save Profile</button>
            </form>
          </div>
          <div class="card">
            <h2 style="margin-bottom:0.8rem;">Products & Services</h2>
            <form id="prodForm" style="margin-bottom:1rem;padding-bottom:1rem;border-bottom:1px solid var(--border);">
              <div class="form-group"><label class="form-label">Name *</label><input class="form-control" id="pName" required/></div>
              <div class="grid-2">
                <div class="form-group"><label class="form-label">Price (₹) *</label><input class="form-control" id="pPrice" type="number" step="0.01" min="0" required/></div>
                <div class="form-group"><label class="form-label">Cost Price (₹)</label><input class="form-control" id="pCost" type="number" step="0.01" min="0"/></div>
              </div>
              <div class="form-group"><label class="form-label">Category Tag</label><input class="form-control" id="pTag" value="General"/></div>
              <div class="form-group"><label class="form-label">Description</label><input class="form-control" id="pDesc"/></div>
              <button class="btn btn-primary btn-sm" type="submit">+ Add Item</button>
            </form>
            {% for p in prods %}
              <div style="display:flex;justify-content:space-between;align-items:center;padding:0.55rem 0;border-bottom:1px solid var(--border);">
                <div><strong>{{ p.name }}</strong> <span class="badge badge-live">{{ p.category_tag }}</span><div style="font-size:0.78rem;color:var(--text-muted);" class="tabular-nums">₹{{ p.price }}{% if p.cost_price is not none %} (Cost ₹{{ p.cost_price }}){% endif %}</div></div>
                <button class="btn btn-outline btn-sm" onclick="delProd({{ p.id }})" type="button">Delete</button>
              </div>
            {% endfor %}
          </div>
        </div>
        """,
        """<script>
        document.getElementById("profForm")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const btn = e.target.querySelector("button"); setLoading(btn, true, "Saving...");
          try { await apiRequest("/api/profile", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target))) }); showToast("Profile saved!"); location.reload(); }
          catch (err) { showToast(err.message, true); setLoading(btn, false); }
        });
        document.getElementById("prodForm")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const btn = e.target.querySelector("button"); setLoading(btn, true, "Adding...");
          try {
            await apiRequest("/api/products", { method: "POST", body: JSON.stringify({ name: pName.value, price: pPrice.value, cost_price: pCost.value, category_tag: pTag.value, description: pDesc.value }) });
            showToast("Item added!"); location.reload();
          } catch (err) { showToast(err.message, true); setLoading(btn, false); }
        });
        async function delProd(id) { await apiRequest(`/api/products/${id}`, { method: "DELETE" }); showToast("Deleted"); location.reload(); }
        </script>""",
        prof=prof, prods=prods,
    )


@app.route("/content-studio")
@login_required
def content_studio():
    uid = g.current_user["id"]
    db = get_db()
    prods = [dict(r) for r in db.execute("SELECT * FROM products WHERE user_id = ? ORDER BY name", (uid,)).fetchall()]
    hist = [dict(r) for r in db.execute("SELECT * FROM generated_content WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()]
    return render_app_page(
        "content",
        "AI Content Studio",
        """
        <div class="grid-2" style="align-items:start;">
          <div class="card">
            <h2 style="margin-bottom:0.8rem;">Generate 7 Copy Formats</h2>
            <form id="cForm">
              <div class="form-group"><label class="form-label">Select Product</label><select class="form-control" id="cSel"><option value="">— Custom —</option>{% for p in prods %}<option value="{{ p.name }}" data-d="₹{{ p.price }} - {{ p.description }}">{{ p.name }} (₹{{ p.price }})</option>{% endfor %}</select></div>
              <div class="form-group"><label class="form-label">Product / Offer Name *</label><input class="form-control" id="cName" required/></div>
              <div class="form-group"><label class="form-label">Details / Price</label><input class="form-control" id="cDetails"/></div>
              <div class="grid-2">
                <div class="form-group"><label class="form-label">Platform</label><select class="form-control" id="cPlat"><option>Instagram</option><option>WhatsApp Business</option><option>Facebook</option><option>Google Business</option></select></div>
                <div class="form-group"><label class="form-label">Tone</label><select class="form-control" id="cTone"><option>Friendly</option><option>Luxury</option><option>Urgent/FOMO</option><option>Desi/Relatable</option><option>Professional</option></select></div>
              </div>
              <div class="grid-2">
                <div class="form-group"><label class="form-label">Language</label><select class="form-control" id="cLang"><option>English</option><option>Hinglish</option><option>Local + English Mix</option></select></div>
                <div class="form-group"><label class="form-label">Target Audience</label><input class="form-control" id="cAud"/></div>
              </div>
              <button class="btn btn-primary" style="width:100%;" type="submit">Generate Copy</button>
            </form>
          </div>
          <div id="cOut" style="display:flex;flex-direction:column;gap:0.75rem;">
            <div class="card" style="color:var(--text-muted);">Generated copy cards will appear here.</div>
          </div>
        </div>
        <div class="card" style="margin-top:1.25rem;">
          <h3 style="margin-bottom:0.6rem;">Saved History</h3>
          {% for h in hist %}<div style="padding:0.55rem 0;border-bottom:1px solid var(--border);"><strong>{{ h.product_name }}</strong> <span class="badge badge-live">{{ h.platform }} • {{ h.tone }}</span><div style="font-size:0.8rem;white-space:pre-line;margin-top:0.25rem;">{{ h.whatsapp_promo }}</div></div>{% endfor %}
        </div>
        """,
        """<script>
        cSel?.addEventListener("change", () => { if (cSel.value) { cName.value = cSel.value; cDetails.value = cSel.selectedOptions[0].dataset.d || ""; } });
        cForm?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const btn = e.target.querySelector("button"); setLoading(btn, true, "Generating...");
          try {
            const res = await apiRequest("/api/content/generate", { method: "POST", body: JSON.stringify({ product_name: cName.value, product_details: cDetails.value, platform: cPlat.value, content_type: "Promotional Post", tone: cTone.value, language_style: cLang.value, target_audience: cAud.value }) });
            const it = res.content; const ctas = JSON.parse(it.cta_suggestions || "[]");
            const cards = [["Instagram Caption", it.instagram_caption], ["Facebook Post", it.facebook_post], ["Paid Ad Copy", it.ad_copy], ["Product Description", it.product_description], ["Hashtags", it.hashtags], ["WhatsApp Promo", it.whatsapp_promo], ["3 CTAs", ctas.join("\\n")]];
            cOut.innerHTML = cards.map(([t, txt]) => `<div class="card"><div style="display:flex;justify-content:space-between;margin-bottom:0.35rem;"><strong>${t}</strong><button class="btn btn-outline btn-sm" onclick="copyText(${JSON.stringify(txt||'')})">Copy</button></div><div style="white-space:pre-line;font-size:0.83rem;">${txt||''}</div></div>`).join("");
            showToast("Generated & saved!");
          } catch (err) { showToast(err.message, true); }
          finally { setLoading(btn, false); }
        });
        </script>""",
        prods=prods, hist=hist,
    )


@app.route("/campaigns")
@login_required
def campaigns():
    uid = g.current_user["id"]
    rows = get_db().execute("SELECT * FROM campaigns WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()
    camps = []
    for r in rows:
        d = dict(r)
        try: d["kpis"] = json.loads(d.get("expected_kpis_json") or "{}")
        except Exception: d["kpis"] = {}
        camps.append(d)
    return render_app_page(
        "campaigns",
        "AI Campaign Planner",
        """
        <div class="card" style="margin-bottom:1.15rem;">
          <h2 style="margin-bottom:0.75rem;">New Campaign Plan</h2>
          <form id="campForm" class="grid-4">
            <div class="form-group"><label class="form-label">Goal / Product *</label><input class="form-control" id="cgGoal" required/></div>
            <div class="form-group"><label class="form-label">Platform</label><select class="form-control" id="cgPlat"><option>Instagram & WhatsApp</option><option>Instagram Reels</option><option>WhatsApp Business</option></select></div>
            <div class="form-group"><label class="form-label">Days</label><input class="form-control" id="cgDays" type="number" value="7" min="1" max="90"/></div>
            <div class="form-group"><label class="form-label">Budget (₹)</label><input class="form-control" id="cgBud" type="number" value="2500" min="0"/></div>
            <div style="grid-column:1/-1;"><button class="btn btn-primary" type="submit">Generate Campaign</button></div>
          </form>
        </div>
        <div style="display:flex;flex-direction:column;gap:0.9rem;">
          {% for c in camps %}
          <div class="card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.4rem;">
              <strong>{{ c.campaign_name }}</strong>
              <div style="display:flex;gap:0.4rem;align-items:center;">
                <span class="badge badge-demo">AI Estimate — Not Guaranteed</span>
                <select class="form-control" style="width:auto;padding:0.25rem 0.5rem;" onchange="setSt({{ c.id }}, this.value)">
                  {% for s in ['Draft','Active','Completed'] %}<option {% if c.status==s %}selected{% endif %}>{{ s }}</option>{% endfor %}
                </select>
              </div>
            </div>
            <p style="font-size:0.83rem;"><strong>Objective:</strong> {{ c.objective }} | <strong>Audience:</strong> {{ c.target_audience }}</p>
            <p style="font-size:0.83rem;white-space:pre-line;margin-top:0.35rem;"><strong>Content:</strong> {{ c.content_strategy }}</p>
            <p style="font-size:0.83rem;margin-top:0.35rem;"><strong>Promo:</strong> {{ c.promotional_strategy }}</p>
            <div style="font-size:0.78rem;color:var(--text-muted);margin-top:0.35rem;" class="tabular-nums">Reach: {{ c.kpis.get('estimated_reach','—') }} | Clicks: {{ c.kpis.get('estimated_clicks','—') }} | Conv: {{ c.kpis.get('estimated_conversions','—') }}</div>
          </div>
          {% endfor %}
        </div>
        """,
        """<script>
        campForm?.addEventListener("submit", async (e) => {
          e.preventDefault(); const btn = e.target.querySelector("button"); setLoading(btn, true, "Planning...");
          try { await apiRequest("/api/campaigns/generate", { method: "POST", body: JSON.stringify({ focus_goal: cgGoal.value, platform: cgPlat.value, duration_days: cgDays.value, suggested_budget: cgBud.value }) }); showToast("Campaign saved!"); location.reload(); }
          catch (err) { showToast(err.message, true); setLoading(btn, false); }
        });
        async function setSt(id, status) { await apiRequest(`/api/campaigns/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) }); showToast("Status updated"); }
        </script>""",
        camps=camps,
    )


@app.route("/segments")
@login_required
def segments():
    uid = g.current_user["id"]
    segs = [dict(r) for r in get_db().execute("SELECT * FROM customer_segments WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    return render_app_page(
        "segments",
        "Customer Segments",
        """
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;margin-bottom:1rem;">
          <span class="badge badge-demo">AI-Suggested Audience Hypothesis — Validate with Campaign Data</span>
          <button id="genSegBtn" class="btn btn-primary" type="button">Generate 4 Segments</button>
        </div>
        <div class="grid-2">
          {% for s in segs %}
          <div class="card">
            <div style="display:flex;justify-content:space-between;margin-bottom:0.35rem;"><strong>{{ s.segment_name }}</strong><span class="badge badge-live">{{ s.best_platform }}</span></div>
            <p style="font-size:0.83rem;color:var(--text-muted);margin-bottom:0.4rem;">{{ s.description }}</p>
            <p style="font-size:0.82rem;"><strong>Needs:</strong> {{ s.pain_points_needs }}</p>
            <p style="font-size:0.82rem;margin-top:0.3rem;"><strong>Message:</strong> {{ s.recommended_message }}</p>
          </div>
          {% endfor %}
        </div>
        """,
        """<script>
        genSegBtn?.addEventListener("click", async (e) => {
          setLoading(e.currentTarget, true, "Generating...");
          try { await apiRequest("/api/segments/generate", { method: "POST" }); showToast("4 segments created!"); location.reload(); }
          catch (err) { showToast(err.message, true); setLoading(e.currentTarget, false); }
        });
        </script>""",
        segs=segs,
    )


@app.route("/offers")
@login_required
def offers():
    uid = g.current_user["id"]
    offs = [dict(r) for r in get_db().execute("SELECT * FROM promotional_offers WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    return render_app_page(
        "offers",
        "Smart Offer Generator",
        """
        <div class="card" style="margin-bottom:1rem;display:flex;gap:0.6rem;flex-wrap:wrap;">
          <input class="form-control" id="offCtx" style="flex:1;min-width:220px;" placeholder="Optional context (e.g., weekday rush, festive box)"/>
          <button id="genOffBtn" class="btn btn-primary" type="button">Generate 6 Margin-Safe Offers</button>
        </div>
        <div class="grid-3">
          {% for o in offs %}
          <div class="card">
            <span class="badge badge-live" style="margin-bottom:0.35rem;">{{ o.offer_type }}</span>
            <h3 style="font-size:1rem;margin-bottom:0.3rem;">{{ o.headline }}</h3>
            <p style="font-size:0.82rem;margin-bottom:0.3rem;">{{ o.offer_details }}</p>
            <p style="font-size:0.8rem;color:var(--primary);font-weight:600;">{{ o.discount_value }}</p>
            <p style="font-size:0.78rem;margin-top:0.3rem;"><strong>Margin Guardrail:</strong> {{ o.margin_protection_note }}</p>
            <p style="font-size:0.78rem;color:var(--text-muted);margin-top:0.25rem;">{{ o.why_it_works }}</p>
          </div>
          {% endfor %}
        </div>
        """,
        """<script>
        genOffBtn?.addEventListener("click", async (e) => {
          setLoading(e.currentTarget, true, "Generating...");
          try { await apiRequest("/api/offers/generate", { method: "POST", body: JSON.stringify({ context_note: offCtx.value }) }); showToast("6 offers generated!"); location.reload(); }
          catch (err) { showToast(err.message, true); setLoading(e.currentTarget, false); }
        });
        </script>""",
        offs=offs,
    )


@app.route("/analytics")
@login_required
def analytics():
    uid = g.current_user["id"]
    camps = [dict(r) for r in get_db().execute("SELECT id, campaign_name FROM campaigns WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    return render_app_page(
        "analytics",
        "Marketing Analytics",
        """
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;margin-bottom:1rem;">
          <span style="font-size:0.8rem;color:var(--text-muted);">Manual metric logger (no live ad tokens connected).</span>
          <div style="display:flex;gap:0.4rem;">
            <button id="addDemoM" class="btn btn-outline btn-sm" type="button">+ Demo Metrics</button>
            <button id="togDemoM" class="btn btn-outline btn-sm" type="button">Hide Demo</button>
          </div>
        </div>
        <div class="grid-4" style="margin-bottom:1rem;">
          <div class="card"><div class="kpi-label">CTR</div><div id="kCtr" class="kpi-value tabular-nums">0%</div></div>
          <div class="card"><div class="kpi-label">Conv. Rate</div><div id="kCvr" class="kpi-value tabular-nums">0%</div></div>
          <div class="card"><div class="kpi-label">Cost / Conv.</div><div id="kCpa" class="kpi-value tabular-nums">₹0</div></div>
          <div class="card"><div class="kpi-label">ROAS</div><div id="kRoas" class="kpi-value tabular-nums">0x</div></div>
        </div>
        <div class="grid-2" style="margin-bottom:1rem;">
          <div class="card"><div style="height:230px;"><canvas id="barC"></canvas></div></div>
          <div class="card"><div style="height:230px;"><canvas id="pieC"></canvas></div></div>
        </div>
        <div class="card" style="margin-bottom:1rem;">
          <h3 style="margin-bottom:0.6rem;">Log Campaign Metric</h3>
          <form id="mForm" class="grid-4">
            <div class="form-group"><label class="form-label">Campaign</label><select class="form-control" id="mCamp"><option value="">General</option>{% for c in camps %}<option value="{{ c.id }}">{{ c.campaign_name }}</option>{% endfor %}</select></div>
            <div class="form-group"><label class="form-label">Date</label><input class="form-control" id="mDate" type="date" required/></div>
            <div class="form-group"><label class="form-label">Impressions</label><input class="form-control" id="mImp" type="number" min="0" required/></div>
            <div class="form-group"><label class="form-label">Clicks</label><input class="form-control" id="mClk" type="number" min="0" required/></div>
            <div class="form-group"><label class="form-label">Engagement</label><input class="form-control" id="mEng" type="number" min="0" value="0"/></div>
            <div class="form-group"><label class="form-label">Conversions</label><input class="form-control" id="mConv" type="number" min="0" required/></div>
            <div class="form-group"><label class="form-label">Spend (₹)</label><input class="form-control" id="mSp" type="number" step="0.01" min="0" required/></div>
            <div class="form-group"><label class="form-label">Revenue (₹)</label><input class="form-control" id="mRev" type="number" step="0.01" min="0" required/></div>
            <div style="grid-column:1/-1;"><button class="btn btn-primary btn-sm" type="submit">Save Metric</button></div>
          </form>
        </div>
        <div class="card"><table><thead><tr><th>Date</th><th>Campaign</th><th>Imp.</th><th>Clicks</th><th>Conv.</th><th>Spend / Rev</th><th>Tag</th></tr></thead><tbody id="mBody"></tbody></table></div>
        """,
        """<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
        <script>
        let allM = [], showDemo = true, bChart = null, pChart = null;
        function drawM() {
          const rows = showDemo ? allM : allM.filter(r => !r.is_demo_data);
          const imp = rows.reduce((a,r)=>a+r.impressions,0), clk = rows.reduce((a,r)=>a+r.clicks,0), conv = rows.reduce((a,r)=>a+r.conversions,0), sp = rows.reduce((a,r)=>a+r.spend,0), rev = rows.reduce((a,r)=>a+r.revenue_generated,0);
          kCtr.textContent = (imp ? (clk/imp*100).toFixed(2) : "0.00") + "%";
          kCvr.textContent = (clk ? (conv/clk*100).toFixed(2) : "0.00") + "%";
          kCpa.textContent = "₹" + (conv ? Math.round(sp/conv) : 0);
          kRoas.textContent = (sp ? (rev/sp).toFixed(2) : "0.00") + "x";
          mBody.innerHTML = rows.map(r => `<tr><td>${r.recorded_date}</td><td>${r.campaign_name||'General'}</td><td>${r.impressions}</td><td>${r.clicks}</td><td>${r.conversions}</td><td>₹${r.spend} / ₹${r.revenue_generated}</td><td><span class="badge ${r.is_demo_data?'badge-demo':'badge-live'}">${r.is_demo_data?'DEMO DATA':'LIVE RECORDED METRICS'}</span></td></tr>`).join("") || "<tr><td colspan='7'>No data</td></tr>";
          if (bChart) bChart.destroy(); if (pChart) pChart.destroy();
          bChart = new Chart(barC, { type: "bar", data: { labels: rows.map((r,i)=>r.recorded_date+' #'+(i+1)), datasets: [{ label: "Clicks", data: rows.map(r=>r.clicks), backgroundColor: "#10B981" }, { label: "Conversions", data: rows.map(r=>r.conversions), backgroundColor: "#059669" }] }, options: { responsive: true, maintainAspectRatio: false } });
          pChart = new Chart(pieC, { type: "doughnut", data: { labels: ["Impressions","Clicks","Conversions"], datasets: [{ data: [imp,clk,conv], backgroundColor: ["#CBD5E1","#10B981","#0B2522"] }] }, options: { responsive: true, maintainAspectRatio: false } });
        }
        async function loadM() { const d = await apiRequest("/api/metrics"); allM = d.metrics || []; drawM(); }
        document.addEventListener("DOMContentLoaded", () => {
          loadM();
          togDemoM.onclick = () => { showDemo = !showDemo; togDemoM.textContent = showDemo ? "Hide Demo" : "Show Demo"; drawM(); };
          addDemoM.onclick = async () => { await apiRequest("/api/metrics/demo", { method: "POST" }); loadM(); };
          mForm.onsubmit = async (e) => { e.preventDefault(); await apiRequest("/api/metrics", { method: "POST", body: JSON.stringify({ campaign_id: mCamp.value||null, recorded_date: mDate.value, impressions: mImp.value, clicks: mClk.value, engagement: mEng.value, conversions: mConv.value, spend: mSp.value, revenue_generated: mRev.value }) }); mForm.reset(); loadM(); };
        });
        </script>""",
        camps=camps,
    )


@app.route("/recommendations")
@login_required
def recommendations():
    uid = g.current_user["id"]
    rows = get_db().execute("SELECT * FROM ai_recommendations WHERE user_id = ? ORDER BY id DESC LIMIT 5", (uid,)).fetchall()
    audits = []
    for r in rows:
        d = dict(r)
        for k in ("weaknesses", "content_improvements", "audience_improvements", "promo_improvements", "next_actions"):
            d[k] = json.loads(d.get(k + "_json") or "[]")
        audits.append(d)
    return render_app_page(
        "audit",
        "AI Audit & Fixes",
        """
        <div style="margin-bottom:1rem;"><button id="runAud" class="btn btn-primary" type="button">Run AI Performance Audit</button></div>
        {% for a in audits %}
        <div class="card" style="margin-bottom:1rem;">
          <p style="margin-bottom:0.6rem;"><strong>Summary:</strong> {{ a.performance_summary }}</p>
          <div class="grid-2">
            <div><strong>Weaknesses</strong><ul style="padding-left:1.1rem;">{% for x in a.weaknesses %}<li>{{ x }}</li>{% endfor %}</ul></div>
            <div><strong>Next Actions</strong><ul style="padding-left:1.1rem;">{% for x in a.next_actions %}<li>{{ x }}</li>{% endfor %}</ul></div>
          </div>
        </div>
        {% else %}<div class="card" style="color:var(--text-muted);">Log metrics first, then click Run AI Performance Audit.</div>{% endfor %}
        """,
        """<script>
        runAud?.addEventListener("click", async (e) => {
          setLoading(e.currentTarget, true, "Auditing...");
          try { await apiRequest("/api/recommendations/generate", { method: "POST" }); showToast("Audit ready!"); location.reload(); }
          catch (err) { showToast(err.message, true); setLoading(e.currentTarget, false); }
        });
        </script>""",
        audits=audits,
    )


@app.route("/ai-doctor")
@login_required
def ai_doctor():
    uid = g.current_user["id"]
    msgs = [dict(r) for r in get_db().execute("SELECT role, message FROM chat_history WHERE user_id = ? ORDER BY id ASC LIMIT 40", (uid,)).fetchall()]
    return render_app_page(
        "doctor",
        "AI Marketing Doctor",
        """
        <div class="card" style="margin-bottom:0.75rem;display:flex;gap:0.4rem;flex-wrap:wrap;">
          <button class="btn btn-outline btn-sm chip" data-q="Build a 7-day WhatsApp & Instagram plan">7-day WhatsApp & IG plan</button>
          <button class="btn btn-outline btn-sm chip" data-q="Why is my CTR low and how do I fix it?">Fix low CTR</button>
          <button class="btn btn-outline btn-sm chip" data-q="Design a festival bundle offer">Festival bundle</button>
          <button id="clrChat" class="btn btn-outline btn-sm" style="margin-left:auto;">Clear Chat</button>
        </div>
        <div class="card" style="display:flex;flex-direction:column;height:520px;">
          <div id="cBox" style="flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:0.65rem;margin-bottom:0.75rem;">
            {% for m in msgs %}<div style="max-width:80%;padding:0.65rem 0.85rem;border-radius:10px;white-space:pre-line;{% if m.role=='user' %}align-self:flex-end;background:#059669;color:#fff;{% else %}align-self:flex-start;background:#F1F5F9;{% endif %}">{{ m.message }}</div>{% endfor %}
          </div>
          <form id="cChatForm" style="display:flex;gap:0.5rem;"><input class="form-control" id="cChatIn" placeholder="Ask AI Marketing Doctor..." required/><button class="btn btn-primary" type="submit">Send</button></form>
        </div>
        """,
        """<script>
        function addB(role, txt) {
          const d = document.createElement("div");
          d.style.cssText = "max-width:80%;padding:0.65rem 0.85rem;border-radius:10px;white-space:pre-line;" + (role==="user" ? "align-self:flex-end;background:#059669;color:#fff;" : "align-self:flex-start;background:#F1F5F9;");
          d.textContent = txt; cBox.appendChild(d); cBox.scrollTop = cBox.scrollHeight;
        }
        async function askD(q) {
          addB("user", q); cChatIn.value = "";
          const btn = cChatForm.querySelector("button"); setLoading(btn, true, "...");
          try { const r = await apiRequest("/api/ai-doctor/chat", { method: "POST", body: JSON.stringify({ message: q }) }); addB("assistant", r.reply); }
          catch (err) { showToast(err.message, true); }
          finally { setLoading(btn, false); }
        }
        cChatForm?.addEventListener("submit", e => { e.preventDefault(); if (cChatIn.value.trim()) askD(cChatIn.value.trim()); });
        document.querySelectorAll(".chip").forEach(b => b.onclick = () => askD(b.dataset.q));
        clrChat?.addEventListener("click", async () => { await apiRequest("/api/ai-doctor/clear", { method: "POST" }); location.reload(); });
        </script>""",
        msgs=msgs,
    )


@app.route("/business-model")
@login_required
def business_model():
    return render_app_page(
        "model",
        "Business Model & Competitors",
        """
        <div class="grid-3" style="margin-bottom:1.15rem;">
          <div class="card"><div class="kpi-label">Starter</div><div class="kpi-value">₹0 / mo</div><p style="color:var(--text-muted);">Core catalog, copy & segments for micro-sellers.</p></div>
          <div class="card" style="border-color:var(--primary);"><div class="kpi-label">Growth</div><div class="kpi-value">₹299 / mo</div><p style="color:var(--text-muted);">Campaigns, margin-safe offers, charts & AI audits.</p></div>
          <div class="card"><div class="kpi-label">Pro Shop</div><div class="kpi-value">₹799 / mo</div><p style="color:var(--text-muted);">Full AI Marketing Doctor & multi-campaign tracking.</p></div>
        </div>
        <div class="card">
          <h2 style="margin-bottom:0.6rem;">Competitor Matrix</h2>
          <table><thead><tr><th>Feature</th><th>MarketMate AI</th><th>Canva</th><th>Buffer</th><th>Local Agencies</th></tr></thead>
          <tbody>
            <tr><td>Shop + Cost-Aware Copy & Offers</td><td><strong>Yes</strong></td><td>Templates</td><td>No</td><td>Manual</td></tr>
            <tr><td>Analytics + AI Audit Doctor</td><td><strong>Yes</strong></td><td>No</td><td>Basic</td><td>Monthly</td></tr>
            <tr><td>Typical Cost</td><td><strong>₹0–₹799/mo</strong></td><td>₹500+/mo</td><td>₹500+/mo</td><td>₹25k–₹1L/mo</td></tr>
          </tbody></table>
        </div>
        """,
    )


# ==============================================================================
# 7. REST API ENDPOINTS
# ==============================================================================
def api_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        uid = session.get("user_id")
        if not uid:
            return jsonify({"error": "Unauthorized"}), 401
        return fn(uid, *args, **kwargs)
    return wrapper


def ctx_for_user(db, uid: int):
    prof = db.execute("SELECT * FROM business_profiles WHERE user_id = ?", (uid,)).fetchone()
    prods = [dict(r) for r in db.execute("SELECT * FROM products WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    camps = [dict(r) for r in db.execute("SELECT * FROM campaigns WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    mets = [dict(r) for r in db.execute("SELECT * FROM campaign_metrics WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall()]
    return dict(prof) if prof else None, prods, camps, mets


@app.post("/api/seed-demo")
@api_auth
def api_seed_demo(uid: int):
    db = get_db()
    demo_id = seed_judge_demo_user(db)
    if not db.execute("SELECT id FROM business_profiles WHERE user_id = ?", (uid,)).fetchone():
        dp = db.execute("SELECT * FROM business_profiles WHERE user_id = ?", (demo_id,)).fetchone()
        if dp:
            db.execute(
                "INSERT INTO business_profiles (user_id, business_name, category, description, location, currency, target_audience, marketing_goals, preferred_platforms) VALUES (?,?,?,?,?,?,?,?,?)",
                (uid, dp["business_name"], dp["category"], dp["description"], dp["location"], dp["currency"], dp["target_audience"], dp["marketing_goals"], dp["preferred_platforms"]),
            )
        for p in db.execute("SELECT * FROM products WHERE user_id = ?", (demo_id,)).fetchall():
            db.execute("INSERT INTO products (user_id, name, description, price, cost_price, category_tag) VALUES (?,?,?,?,?,?)", (uid, p["name"], p["description"], p["price"], p["cost_price"], p["category_tag"]))
        db.commit()
    return jsonify({"ok": True}), 201


@app.post("/api/profile")
@api_auth
def api_profile(uid: int):
    d = request.get_json(silent=True) or {}
    name = (d.get("business_name") or "").strip()
    cat = (d.get("category") or "").strip()
    if not name or not cat:
        return jsonify({"error": "Business name and category required."}), 400
    db = get_db()
    if db.execute("SELECT id FROM business_profiles WHERE user_id = ?", (uid,)).fetchone():
        db.execute(
            "UPDATE business_profiles SET business_name=?, category=?, description=?, location=?, target_audience=?, marketing_goals=?, preferred_platforms=?, updated_at=datetime('now') WHERE user_id=?",
            (name, cat, (d.get("description") or "").strip(), (d.get("location") or "").strip(), (d.get("target_audience") or "").strip(), (d.get("marketing_goals") or "").strip(), (d.get("preferred_platforms") or "").strip(), uid),
        )
    else:
        db.execute(
            "INSERT INTO business_profiles (user_id, business_name, category, description, location, target_audience, marketing_goals, preferred_platforms) VALUES (?,?,?,?,?,?,?,?)",
            (uid, name, cat, (d.get("description") or "").strip(), (d.get("location") or "").strip(), (d.get("target_audience") or "").strip(), (d.get("marketing_goals") or "").strip(), (d.get("preferred_platforms") or "").strip()),
        )
    db.commit()
    return jsonify({"ok": True})


@app.post("/api/products")
@api_auth
def api_add_product(uid: int):
    d = request.get_json(silent=True) or {}
    name = (d.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Name required."}), 400
    price = float(d.get("price") or 0)
    cost = float(d["cost_price"]) if d.get("cost_price") not in (None, "") else None
    get_db().execute(
        "INSERT INTO products (user_id, name, description, price, cost_price, category_tag) VALUES (?,?,?,?,?,?)",
        (uid, name, (d.get("description") or "").strip(), price, cost, (d.get("category_tag") or "General").strip()),
    )
    get_db().commit()
    return jsonify({"ok": True}), 201


@app.delete("/api/products/<int:pid>")
@api_auth
def api_del_product(uid: int, pid: int):
    get_db().execute("DELETE FROM products WHERE id = ? AND user_id = ?", (pid, uid))
    get_db().commit()
    return jsonify({"ok": True})


@app.post("/api/content/generate")
@api_auth
def api_gen_content(uid: int):
    d = request.get_json(silent=True) or {}
    pname = (d.get("product_name") or "").strip()
    if not pname:
        return jsonify({"error": "Product name required."}), 400
    prof, prods, _, _ = ctx_for_user(get_db(), uid)
    try:
        out = _structured_call(
            "Write clear, practical marketing copy tailored to the shop.",
            f"{_format_context(prof, prods)}\nProduct: {pname}\nDetails: {d.get('product_details','')}\nPlatform: {d.get('platform','Instagram')}\nTone: {d.get('tone','Friendly')}\nLanguage: {d.get('language_style','English')}\nAudience: {d.get('target_audience','')}",
            ContentStudioOutput,
        )
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    cur = get_db().execute(
        "INSERT INTO generated_content (user_id, product_name, platform, content_type, tone, language_style, instagram_caption, facebook_post, ad_copy, product_description, hashtags, whatsapp_promo, cta_suggestions) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, pname, d.get("platform","Instagram"), d.get("content_type","Promo"), d.get("tone","Friendly"), d.get("language_style","English"), out["instagram_caption"], out["facebook_post"], out["ad_copy"], out["product_description"], out["hashtags"], out["whatsapp_promo"], json.dumps(out["cta_suggestions"])),
    )
    get_db().commit()
    row = dict(get_db().execute("SELECT * FROM generated_content WHERE id = ?", (cur.lastrowid,)).fetchone())
    return jsonify({"ok": True, "content": row}), 201


@app.post("/api/campaigns/generate")
@api_auth
def api_gen_campaign(uid: int):
    d = request.get_json(silent=True) or {}
    goal = (d.get("focus_goal") or "").strip()
    if not goal:
        return jsonify({"error": "Goal required."}), 400
    prof, prods, _, _ = ctx_for_user(get_db(), uid)
    try:
        out = _structured_call(
            "Create realistic small-business campaigns. Always prefix reach, clicks, and conversions with 'AI Estimate - Not Guaranteed'.",
            f"{_format_context(prof, prods)}\nGoal: {goal}\nPlatform: {d.get('platform','Instagram & WhatsApp')}\nDays: {d.get('duration_days',7)}\nBudget ₹: {d.get('suggested_budget',2500)}",
            CampaignPlanOutput,
        )
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    kpis = {"estimated_reach": out["estimated_reach"], "estimated_clicks": out["estimated_clicks"], "estimated_conversions": out["estimated_conversions"]}
    get_db().execute(
        "INSERT INTO campaigns (user_id, campaign_name, objective, target_audience, platform, duration_days, content_strategy, promotional_strategy, suggested_budget, expected_kpis_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,'Draft')",
        (uid, out["campaign_name"], out["objective"], out["target_audience"], d.get("platform","Instagram & WhatsApp"), int(d.get("duration_days") or 7), out["content_strategy"], out["promotional_strategy"], float(out.get("suggested_budget") or d.get("suggested_budget") or 0), json.dumps(kpis)),
    )
    get_db().commit()
    return jsonify({"ok": True}), 201


@app.patch("/api/campaigns/<int:cid>/status")
@api_auth
def api_camp_status(uid: int, cid: int):
    st = (request.get_json(silent=True) or {}).get("status")
    if st in {"Draft", "Active", "Completed"}:
        get_db().execute("UPDATE campaigns SET status = ? WHERE id = ? AND user_id = ?", (st, cid, uid))
        get_db().commit()
    return jsonify({"ok": True})


@app.post("/api/segments/generate")
@api_auth
def api_gen_segments(uid: int):
    prof, prods, _, _ = ctx_for_user(get_db(), uid)
    try:
        out = _structured_call("Generate 4 distinct customer segments for this business.", _format_context(prof, prods), SegmentsOutput)
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    db = get_db()
    db.execute("DELETE FROM customer_segments WHERE user_id = ?", (uid,))
    for s in out["segments"]:
        db.execute("INSERT INTO customer_segments (user_id, segment_name, description, demographics_interests, pain_points_needs, recommended_message, best_platform) VALUES (?,?,?,?,?,?,?)", (uid, s["segment_name"], s["description"], s["demographics_interests"], s["pain_points_needs"], s["recommended_message"], s["best_platform"]))
    db.commit()
    return jsonify({"ok": True}), 201


@app.post("/api/offers/generate")
@api_auth
def api_gen_offers(uid: int):
    note = ((request.get_json(silent=True) or {}).get("context_note") or "").strip()
    prof, prods, _, _ = ctx_for_user(get_db(), uid)
    try:
        out = _structured_call(
            "Generate 6 margin-safe promotional offers for small businesses.",
            f"{_format_context(prof, prods)}\nContext: {note or 'General growth'}",
            OffersOutput,
        )
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    db = get_db()
    for o in out["offers"]:
        db.execute("INSERT INTO promotional_offers (user_id, offer_type, headline, offer_details, discount_value, margin_protection_note, why_it_works, validity_suggestion) VALUES (?,?,?,?,?,?,?,?)", (uid, o["offer_type"], o["headline"], o["offer_details"], o["discount_value"], o["margin_protection_note"], o["why_it_works"], o["validity_suggestion"]))
    db.commit()
    return jsonify({"ok": True}), 201


@app.get("/api/metrics")
@api_auth
def api_get_metrics(uid: int):
    rows = [dict(r) for r in get_db().execute("SELECT m.*, c.campaign_name FROM campaign_metrics m LEFT JOIN campaigns c ON c.id = m.campaign_id WHERE m.user_id = ? ORDER BY m.id DESC", (uid,)).fetchall()]
    return jsonify({"metrics": rows})


@app.post("/api/metrics")
@api_auth
def api_post_metrics(uid: int):
    d = request.get_json(silent=True) or {}
    imp, clk, eng, conv = int(d.get("impressions") or 0), int(d.get("clicks") or 0), int(d.get("engagement") or 0), int(d.get("conversions") or 0)
    sp, rev = float(d.get("spend") or 0), float(d.get("revenue_generated") or 0)
    cid = int(d["campaign_id"]) if d.get("campaign_id") else None
    dt = (d.get("recorded_date") or "").strip()
    db = get_db()
    if dt:
        db.execute("INSERT INTO campaign_metrics (user_id, campaign_id, impressions, clicks, engagement, conversions, spend, revenue_generated, is_demo_data, recorded_date) VALUES (?,?,?,?,?,?,?,?,0,?)", (uid, cid, imp, clk, eng, conv, sp, rev, dt))
    else:
        db.execute("INSERT INTO campaign_metrics (user_id, campaign_id, impressions, clicks, engagement, conversions, spend, revenue_generated, is_demo_data) VALUES (?,?,?,?,?,?,?,?,0)", (uid, cid, imp, clk, eng, conv, sp, rev))
    db.commit()
    return jsonify({"ok": True}), 201


@app.post("/api/metrics/demo")
@api_auth
def api_demo_metrics(uid: int):
    db = get_db()
    for imp, clk, eng, conv, sp, rev, dt in [(5200, 210, 390, 29, 1400.0, 9800.0, "2026-12-01"), (7800, 340, 620, 48, 2100.0, 17280.0, "2026-12-04")]:
        db.execute("INSERT INTO campaign_metrics (user_id, campaign_id, impressions, clicks, engagement, conversions, spend, revenue_generated, is_demo_data, recorded_date) VALUES (?,NULL,?,?,?,?,?,?,1,?)", (uid, imp, clk, eng, conv, sp, rev, dt))
    db.commit()
    return jsonify({"ok": True}), 201


@app.post("/api/recommendations/generate")
@api_auth
def api_gen_recs(uid: int):
    prof, prods, camps, mets = ctx_for_user(get_db(), uid)
    if not mets:
        return jsonify({"error": "Pehle Analytics mein koi metric log ya demo data load karo."}), 400
    try:
        out = _structured_call("Audit marketing metrics candidly without inventing numbers.", _format_context(prof, prods, camps, mets), RecommendationsOutput)
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    get_db().execute(
        "INSERT INTO ai_recommendations (user_id, performance_summary, weaknesses_json, content_improvements_json, audience_improvements_json, promo_improvements_json, next_actions_json) VALUES (?,?,?,?,?,?,?)",
        (uid, out["performance_summary"], json.dumps(out["weaknesses"]), json.dumps(out["content_improvements"]), json.dumps(out["audience_improvements"]), json.dumps(out["promo_improvements"]), json.dumps(out["next_actions"])),
    )
    get_db().commit()
    return jsonify({"ok": True}), 201


@app.post("/api/ai-doctor/chat")
@api_auth
def api_doctor_chat(uid: int):
    msg = ((request.get_json(silent=True) or {}).get("message") or "").strip()
    if not msg:
        return jsonify({"error": "Message required."}), 400
    db = get_db()
    prof, prods, camps, mets = ctx_for_user(db, uid)
    hist = [{"role": r["role"], "message": r["message"]} for r in db.execute("SELECT role, message FROM chat_history WHERE user_id = ? ORDER BY id ASC LIMIT 12", (uid,)).fetchall()]
    try:
        client = _get_client()
        contents = [types.Content(role=("model" if h["role"] == "assistant" else "user"), parts=[types.Part.from_text(text=h["message"])]) for h in hist]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=msg)]))
        resp = client.models.generate_content(
            model=app.config["GEMINI_MODEL"],
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=f"You are AI Marketing Doctor for this business:\n{_format_context(prof, prods, camps, mets)}",
                temperature=0.65,
            ),
        )
        reply = (resp.text or "").strip()
    except GeminiServiceError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    except APIError as exc:
        return jsonify({"error": f"Gemini error: {getattr(exc, 'message', 'Failed')}"}), 502
    db.execute("INSERT INTO chat_history (user_id, role, message) VALUES (?, 'user', ?)", (uid, msg))
    db.execute("INSERT INTO chat_history (user_id, role, message) VALUES (?, 'assistant', ?)", (uid, reply))
    db.commit()
    return jsonify({"ok": True, "reply": reply})


@app.post("/api/ai-doctor/clear")
@api_auth
def api_doctor_clear(uid: int):
    get_db().execute("DELETE FROM chat_history WHERE user_id = ?", (uid,))
    get_db().commit()
    return jsonify({"ok": True})


@app.errorhandler(HTTPException)
def on_http_err(err: HTTPException):
    if request.path.startswith("/api/"):
        return jsonify({"error": err.description}), err.code or 500
    return err.description, err.code or 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)