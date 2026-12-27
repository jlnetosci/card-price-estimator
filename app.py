import streamlit as st
import pandas as pd
import gspread
import datetime
import altair as alt
from google.oauth2.service_account import Credentials

st.set_page_config(page_title="Card Price Estimator", page_icon="🎴", layout="centered")

# Helper function to enforce 2 decimal places across all numbers
def fmt_price(val, symbol=""):
    try:
        if pd.isna(val) or val == "" or val is None:
            return "N/A"
        return f"{symbol}{float(val):.2f}"
    except (ValueError, TypeError):
        return "N/A"

# 1. Connect to Google Sheets via Secrets
@st.cache_resource
def get_gspread_client():
    creds_dict = dict(st.secrets["GOOGLE_SERVICE_ACCOUNT"])
    creds_dict["private_key"] = creds_dict["private_key"].replace("\\n", "\n")

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    credentials = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    return gspread.authorize(credentials)

gc = get_gspread_client()

# Fetch SPREADSHEET_ID from Streamlit secrets
SPREADSHEET_ID = st.secrets["SPREADSHEET_ID"]

@st.cache_data(ttl=3600)
def load_all_sheet_data():
    try:
        sh = gc.open_by_key(SPREADSHEET_ID)
        worksheets = sh.worksheets()
    except gspread.exceptions.APIError as e:
        st.error(
            f"Google Sheets API error (HTTP {e.response.status_code}). "
            "Check Manage app logs for details."
        )
        return None, ""

    # Collect tab titles formatted as YYYY-MM-DD
    dated_titles = []
    for ws in worksheets:
        try:
            datetime.datetime.strptime(ws.title, "%Y-%m-%d")
            dated_titles.append(ws.title)
        except ValueError:
            continue

    if not dated_titles:
        st.error("No dated tabs found in Google Sheet.")
        return None, ""

    # Fetch all dated tabs in a single API request instead of 1 per tab
    ranges = [f"'{title}'!A1:Z" for title in dated_titles]
    try:
        res = sh.values_batch_get(ranges)
    except gspread.exceptions.APIError as e:
        st.error(
            f"Failed to read sheet data (HTTP {e.response.status_code}). "
            "Check Manage app logs for details."
        )
        return None, ""

    value_ranges = res.get("valueRanges", [])
    all_records = []

    for title, vr in zip(dated_titles, value_ranges):
        rows = vr.get("values", [])
        if len(rows) < 2:
            continue
        headers = rows[0]
        for row in rows[1:]:
            padded = row + [""] * (len(headers) - len(row))
            record = dict(zip(headers, padded))
            record["Date"] = title
            all_records.append(record)

    if not all_records:
        st.error("No data rows found in dated tabs.")
        return None, ""

    df_all = pd.DataFrame(all_records)
    latest_date = df_all["Date"].max()
    return df_all, latest_date

df_all, sheet_date = load_all_sheet_data()

st.title("Card Price Estimator")
if sheet_date:
    st.caption(f"📅 Latest Data: **{sheet_date}**")

if df_all is not None and not df_all.empty:
    # Filter for latest sheet to populate dropdowns
    df_latest = df_all[df_all["Date"] == sheet_date].copy()

    # Format Card # to maintain leading zeros (e.g., 001, 012, 258)
    df_latest["Card # Str"] = df_latest["Card #"].astype(str).str.zfill(3)

    # 2. Mobile Filters
    set_list = ["All Sets"] + sorted(df_latest["Set"].unique().tolist())
    selected_set = st.selectbox("Set", set_list)

    filtered_df = (
        df_latest
        if selected_set == "All Sets"
        else df_latest[df_latest["Set"] == selected_set].copy()
    )

    # Create dropdown labels: "001 - Card Name • Rarity"
    filtered_df["Select_Label"] = (
        filtered_df["Card # Str"]
        + " - "
        + filtered_df["Card Name"]
        + " • "
        + filtered_df["Rarity"].astype(str)
    )
    card_list = filtered_df["Select_Label"].tolist()

    # Default unselected state
    selected_card_label = st.selectbox(
        "Card",
        card_list,
        index=None,
        placeholder="Select a card...",
    )

    # Render card details and chart ONLY when a card has been chosen
    if selected_card_label:
        card = filtered_df[filtered_df["Select_Label"] == selected_card_label].iloc[0]

        st.divider()

        # 3. Mobile Card View
        col_img, col_info = st.columns([1, 1])

        with col_img:
            if card["Image"]:
                st.image(card["Image"], width="stretch")

        with col_info:
            st.subheader(card["Card Name"])
            st.caption(f"{card['Set']} • #{card['Card # Str']} • {card['Rarity']}")

            # High-impact pricing readout (formatted with 2 decimals)
            st.metric("🎯 Fair Estimation (EUR)", fmt_price(card["Fair Value (€)"], "€"))
            st.metric("Cardmarket Trend (EUR)", fmt_price(card["Cardmarket Trend (€)"], "€"))
            st.metric("TCGplayer (USD)", fmt_price(card["TCGplayer (USD)"], "$"))

        st.divider()

        # 4. Pricing Details Breakdown Table (formatted with 2 decimals)
        with st.expander("Show Valuation Details"):
            st.json({
                "TCGplayer (USD)": fmt_price(card["TCGplayer (USD)"], "$"),
                "TCGplayer Adj (€)": fmt_price(card["TCG Adj (€)"], "€"),
                "Cardmarket Trend (€)": fmt_price(card["Cardmarket Trend (€)"], "€"),
                "Cardmarket Adj (€)": fmt_price(card["CM Adj (€)"], "€"),
                "Estimated Fair Value (€)": fmt_price(card["Fair Value (€)"], "€"),
            })

        st.divider()

        # 5. Daily Price History Chart
        history_df = df_all[
            (df_all["Set"] == card["Set"])
            & (df_all["Card #"].astype(str) == str(card["Card #"]))
        ].copy()

        if not history_df.empty:
            history_df["Fair Value (€)"] = pd.to_numeric(
                history_df["Fair Value (€)"], errors="coerce"
            )
            chart_df = history_df.dropna(subset=["Fair Value (€)"]).sort_values("Date")

            if not chart_df.empty:
                chart = (
                    alt.Chart(chart_df)
                    .mark_line(point=True)
                    .encode(
                        x=alt.X("Date:T", title="Date"),
                        y=alt.Y(
                            "Fair Value (€):Q",
                            title="Fair Value (€)",
                            axis=alt.Axis(format=".2f"),
                        ),
                        tooltip=[
                            alt.Tooltip("Fair Value (€):Q", title="Value (€)", format=".2f")
                        ],
                    )
                    .properties(height=280)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.info("No valid pricing history points available yet.")

# 6. Footer Disclaimer
st.caption(
    """
    ---
    **Disclaimer & Notice**  
- **Personal Use Only:** This app is a personal project created solely for personal use. Please do not submit requests for additional cards, sets, or features.  
- **Price Accuracy & Estimates:** Prices displayed are automated snapshots calculated at the time of daily data retrieval. They represent rough market estimates and should **not** be taken as exact trade values or financial advice. Always verify active listings directly on official platforms (e.g., Cardmarket, TCGplayer) before buying or trading.  
- **Intellectual Property:** Pokémon and Pokémon character names, logos, and card imagery are trademarks and copyrights of Nintendo, Creatures Inc., GAME FREAK, and The Pokémon Company.  
- **No Affiliation:** This application is completely unofficial and is not affiliated with, endorsed by, sponsored by, or associated with Nintendo, The Pokémon Company, TCGdex, Cardmarket, or TCGplayer.
    """
)