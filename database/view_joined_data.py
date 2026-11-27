import json
import gradio as gr
import pandas as pd
import config
from database import db

OUTPUT_CSV = config.BASE_DIR / "database" / "joined_catalog.csv"

JOIN_QUERY = """
WITH best_offer AS (
    SELECT
        product_ref,
        shop_name,
        shop_rating,
        price_eur AS offer_price_eur,
        shipping_cost_eur,
        always_free_shipping,
        free_return_days,
        delivery_text,
        ROW_NUMBER() OVER (
            PARTITION BY product_ref
            ORDER BY price_eur ASC NULLS LAST
        ) AS rn
    FROM offers
)
SELECT
    p.category,
    p.name,
    p.overview_json AS overview,
    p.expert_review_text AS expert_review,
    p.pros_json AS pros,
    p.cons_json AS cons,
    COALESCE(ph.current_price_eur, p.price_eur) AS current_price_eur,
    ph.min_price_30d_eur,
    ph.avg_price_30d_eur,
    ROUND(
        COALESCE(ph.current_price_eur, p.price_eur) - ph.min_price_30d_eur,
        2
    ) AS potential_savings_eur,
    ph.lowest_price_date,
    p.user_rating,
    p.user_review_count,
    p.test_grade,
    bo.shop_name AS best_shop,
    bo.shipping_cost_eur,
    bo.free_return_days,
    bo.delivery_text,
    p.total_offer_count,
    p.url
FROM products p
LEFT JOIN price_history ph
    ON p.product_ref = ph.product_ref
LEFT JOIN best_offer bo
    ON p.product_ref = bo.product_ref AND bo.rn = 1
ORDER BY p.category, current_price_eur ASC NULLS LAST
"""


def _format_json_list(val) -> str:
    """Turn '["Item 1", "Item 2"]' into 'Item 1 | Item 2'."""
    if not val:
        return ""
    try:
        parsed = json.loads(val) if isinstance(val, str) else val
        if isinstance(parsed, list):
            return " | ".join(str(x) for x in parsed)
    except Exception:
        pass
    return str(val)


def load_joined_data() -> pd.DataFrame:
    with db.get_connection() as con:
        df = con.execute(JOIN_QUERY).fetchdf()

    for col in ("overview", "pros", "cons"):
        if col in df.columns:
            df[col] = df[col].apply(_format_json_list)

    return df


def main():
    df = load_joined_data()
    if df.empty:
        print("No data found. Run 'python -m data_extraction.main' first.")
        return

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"Exported {len(df)} joined products to {OUTPUT_CSV}")

    categories = ["All"] + sorted(df["category"].dropna().unique().tolist())

    def filter_table(selected_category: str) -> pd.DataFrame:
        if selected_category == "All":
            return df
        return df[df["category"] == selected_category]

    with gr.Blocks(title="idealo Joined Catalog Viewer") as demo:
        gr.Markdown("## idealo Joined Catalog (`products` + `price_history` + `best_offer`)")
        category_dropdown = gr.Dropdown(
            choices=categories, value="All", label="Filter by Category"
        )
        table = gr.Dataframe(value=df, interactive=False, wrap=True)
        category_dropdown.change(fn=filter_table, inputs=category_dropdown, outputs=table)

    demo.launch()


if __name__ == "__main__":
    main()