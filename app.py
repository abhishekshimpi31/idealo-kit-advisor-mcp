from dotenv import load_dotenv
import gradio as gr

from agents.orchestrator import handle_turn
from agents.session_state import KitItem, SessionState
load_dotenv()


def _render_state_markdown(state: SessionState) -> str:
    budget_str = f"€{state.budget_eur:,.2f}" if state.budget_eur is not None else "Not set"
    savings_str = (
        f"€{state.monthly_savings_eur:,.2f}/mo"
        if state.monthly_savings_eur is not None
        else "Not set"
    )

    lines = [
        "### Session State",
        f"- **Mode:** `{state.mode}`",
        f"- **Category:** `{state.category or 'unset'}`",
        f"- **Budget:** {budget_str}",
        f"- **Monthly Savings:** {savings_str}",
        f"- **Use Case:** {state.use_case or 'unset'}",
    ]
    if state.preferred_brands:
        lines.append(f"- **Brands:** {', '.join(state.preferred_brands)}")
    if state.owned_gear:
        lines.append(f"- **Owned Gear:** {', '.join(state.owned_gear)}")

    lines.append("\n### Current Shortlist")
    if not state.shortlist:
        lines.append("_No products shortlisted yet._")
    else:
        for idx, item in enumerate(state.shortlist, start=1):
            badge = "IN BUDGET" if item.budget_status == "in_budget" else "STRETCH"
            dip = f" | `{item.dip_signal.upper()}`" if item.dip_signal != "neutral" else ""
            lines.append(
                f"{idx}. **{item.name_clean}** — €{item.price_eur:,.2f} "
                f"(`{badge}`{dip})"
            )

    lines.append(f"\n### Active Kit (Total: €{state.kit_total_eur():,.2f})")
    if not state.active_kit:
        lines.append("_No items in kit yet. Add from shortlist below._")
    else:
        for item in state.active_kit:
            lines.append(
                f"- **{item.name_clean}** ({item.product_type}) — "
                f"€{item.price_eur:,.2f} [`{item.priority}`]"
            )

    return "\n".join(lines)


def _shortlist_choices(state: SessionState) -> list[str]:
    return [f"{p.name_clean} (€{p.price_eur:,.2f})" for p in state.shortlist]


def on_send(
    user_message: str,
    chat_history: list[dict[str, str]],
    state: SessionState,
):
    if not user_message or not user_message.strip():
        return "", chat_history, state, _render_state_markdown(state), gr.update()

    msg = user_message.strip()
    try:
        reply = handle_turn(msg, state)
    except Exception as exc:
        reply = f"Something went wrong while processing your request: `{exc}`"

    chat_history = chat_history + [
        {"role": "user", "content": msg},
        {"role": "assistant", "content": reply},
    ]

    choices = _shortlist_choices(state)
    return (
        "",
        chat_history,
        state,
        _render_state_markdown(state),
        gr.update(choices=choices, value=choices[0] if choices else None),
    )


def on_add_to_kit(selected_label: str | None, priority: str, state: SessionState):
    if not selected_label or not state.shortlist:
        return state, _render_state_markdown(state)

    for cand in state.shortlist:
        label = f"{cand.name_clean} (€{cand.price_eur:,.2f})"
        if label == selected_label:
            already_added = any(k.product_ref == cand.product_ref for k in state.active_kit)
            if not already_added:
                state.active_kit.append(
                    KitItem(
                        product_ref=cand.product_ref,
                        name_clean=cand.name_clean,
                        product_type=cand.product_type or "item",
                        price_eur=cand.price_eur,
                        priority=priority,
                        min_price_30d_eur=cand.min_price_30d_eur,
                    )
                )
            break

    return state, _render_state_markdown(state)


def on_clear_session():
    fresh = SessionState()
    return (
        [],
        fresh,
        _render_state_markdown(fresh),
        gr.update(choices=[], value=None),
    )


with gr.Blocks(title="Idealo DE Kit Advisor") as demo:
    session_state = gr.State(value=SessionState)

    gr.Markdown(
        "# Idealo DE Kit Advisor\n"
        "Sandboxed DuckDB + Hybrid Qdrant (Dense + BM25) shopping, kit-planning, and setup assistant."
    )

    with gr.Row():
        # Left column: Chat interface
        with gr.Column(scale=7):
            chatbot = gr.Chatbot(
                label="Advisor Chat",
                height=520,
            )
            with gr.Row():
                user_input = gr.Textbox(
                    placeholder="Ask for a camera, PC build part, espresso setup, or staged kit plan...",
                    show_label=False,
                    scale=8,
                )
                send_btn = gr.Button("Send", variant="primary", scale=1)

            gr.Examples(
                examples=[
                    "I want a compact mirrorless camera for street photography under 800 EUR",
                    "Best graphics card for 1440p gaming under 600 EUR",
                    "Portafilter espresso machine for beginners under 600 EUR",
                    "Compare the top 2 options — which one is better value?",
                    "I have 800 EUR now and can save 150 EUR per month. Build a staged buying plan for my kit.",
                ],
                inputs=user_input,
                label="Quick Prompts",
            )

        # Right column: Live SessionState & Kit Builder
        with gr.Column(scale=3):
            state_panel = gr.Markdown(_render_state_markdown(SessionState()))

            gr.Markdown("---")
            gr.Markdown("#### Add Shortlist Item to Kit")
            shortlist_dropdown = gr.Dropdown(
                label="Shortlisted Product",
                choices=[],
                interactive=True,
            )
            priority_radio = gr.Radio(
                choices=["core", "essential", "optional"],
                value="essential",
                label="Priority",
            )
            with gr.Row():
                add_kit_btn = gr.Button("Add to Kit", variant="secondary")
                reset_btn = gr.Button("Reset Session", variant="stop")

    # Wire events
    send_btn.click(
        fn=on_send,
        inputs=[user_input, chatbot, session_state],
        outputs=[user_input, chatbot, session_state, state_panel, shortlist_dropdown],
    )
    user_input.submit(
        fn=on_send,
        inputs=[user_input, chatbot, session_state],
        outputs=[user_input, chatbot, session_state, state_panel, shortlist_dropdown],
    )
    add_kit_btn.click(
        fn=on_add_to_kit,
        inputs=[shortlist_dropdown, priority_radio, session_state],
        outputs=[session_state, state_panel],
    )
    reset_btn.click(
        fn=on_clear_session,
        inputs=[],
        outputs=[chatbot, session_state, state_panel, shortlist_dropdown],
    )


if __name__ == "__main__":
    demo.launch(
        server_name="127.0.0.1",
        server_port=7860,
        theme=gr.themes.Soft(),
    )