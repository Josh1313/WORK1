import streamlit as st
import pandas as pd
import base64
from io import BytesIO
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
from datetime import datetime
from api_client import api_client

def app():
    st.title("Chat")
    st.title("💬 Data Analysis Chat")
    
    if st.session_state.get('backend_status') != 'healthy':
        st.error("❌ Backend is not connected. Chat is unavailable.")
        return
    
    # Check if dataset is selected
    if 'active_dataset_id' not in st.session_state:
        st.warning("⚠️ No dataset selected. Please select a dataset from the Files page.")
        st.info("👈 Use the sidebar to navigate to Files")
        return
    
    # Show active dataset
    st.success(f"📊 Analyzing: {st.session_state.get('active_dataset_name', 'Unknown Dataset')}")
    
    # Initialize chat history ONLY if not exists or dataset changed
    if 'messages' not in st.session_state or st.session_state.get('last_dataset_id') != st.session_state.active_dataset_id:
        st.session_state.messages = []
        st.session_state.last_dataset_id = st.session_state.active_dataset_id
        try:
            history = api_client.get_chat_history(st.session_state.active_dataset_id)
            st.session_state.messages = [
                {"role": msg['role'], "content": msg['content']}
                for msg in history.get('messages', [])
            ]
        except:
            pass
    
    # Clear chat button at the top
    col1, col2, col3 = st.columns([1, 1, 3])
    with col1:
        if st.button("🗑️ Clear Chat", key="clear_chat_btn"):
            st.session_state.messages = []
            try:
                api_client.clear_chat_history(st.session_state.active_dataset_id)
            except:
                pass
            st.rerun()
    
    # Display chat messages
    for idx, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            show_result_artifact(message.get("metrics"), idx)
            if message.get("derived_dataset"):
                show_derived_dataset_actions(message["derived_dataset"], idx)
    
    # Chat input - Handle submission properly
    if prompt := st.chat_input("Ask me anything about your data...", key="chat_input"):
        # Add user message immediately
        st.session_state.messages.append({"role": "user", "content": prompt})
        
        # Display user message
        with st.chat_message("user"):
            st.markdown(prompt)
        
        # Display assistant response with spinner
        with st.chat_message("assistant"):
            message_placeholder = st.empty()
            
            with st.spinner("Analyzing..."):
                try:
                    response = api_client.chat_query(
                        dataset_id=st.session_state.active_dataset_id,
                        query=prompt
                    )
                    ai_response = response['response']
                    derived_dataset = response.get("derived_dataset")
                    metrics = response.get("metrics")
                    
                    # Add to session state first
                    st.session_state.messages.append({
                        "role": "assistant",
                        "content": ai_response,
                        "metrics": metrics,
                        "derived_dataset": derived_dataset
                    })
                    
                    # Then display
                    message_placeholder.markdown(ai_response)
                    show_result_artifact(metrics, "latest")
                    if derived_dataset:
                        show_derived_dataset_actions(derived_dataset, "latest")
                    
                except Exception as e:
                    error_msg = f"❌ Error: {str(e)}"
                    st.session_state.messages.append({
                        "role": "assistant",
                        "content": error_msg
                    })
                    message_placeholder.error(error_msg)
        
        # Force a clean rerun to update the chat display
        st.rerun()

def show_result_artifact(metrics: dict, key_suffix):
    if show_pandasai_plot_artifact(metrics, key_suffix):
        return
    if show_chart_result(metrics, key_suffix):
        return
    show_table_result(metrics, key_suffix)

def show_pandasai_plot_artifact(metrics: dict, key_suffix) -> bool:
    if not metrics:
        return False

    data = metrics.get("data") or {}
    artifact = data.get("artifact") or {}
    if artifact.get("type") != "matplotlib_chart" or not artifact.get("image_base64"):
        return False

    try:
        image_bytes = base64.b64decode(artifact["image_base64"])
        image = mpimg.imread(BytesIO(image_bytes), format="png")
        fig, ax = plt.subplots(figsize=(10, 6))
        ax.imshow(image)
        ax.axis("off")
        fig.tight_layout(pad=0)
        st.pyplot(fig, clear_figure=True)
        plt.close(fig)
        return True
    except Exception as exc:
        st.warning(f"Chart was generated, but Streamlit could not render it: {exc}")
        return False

def show_chart_result(metrics: dict, key_suffix) -> bool:
    if not metrics:
        return False

    data = metrics.get("data") or {}
    visualization = data.get("visualization")
    records = data.get("records") or data.get("sample")
    if not visualization or not records:
        return False

    try:
        chart_df = pd.DataFrame(records)
    except Exception:
        return False

    x_column = visualization.get("x")
    y_column = visualization.get("y")
    chart_type = visualization.get("type", "bar")
    if chart_df.empty or x_column not in chart_df.columns or y_column not in chart_df.columns:
        return False

    chart_df[x_column] = chart_df[x_column].astype(str)
    chart_title = visualization.get("title") or f"{y_column} by {x_column}"

    if chart_type == "pie":
        spec = {
            "title": chart_title,
            "mark": {"type": "arc", "tooltip": True},
            "encoding": {
                "theta": {"field": y_column, "type": "quantitative"},
                "color": {"field": x_column, "type": "nominal"},
                "tooltip": [
                    {"field": x_column, "type": "nominal"},
                    {"field": y_column, "type": "quantitative"}
                ]
            },
            "view": {"stroke": None}
        }
    else:
        mark_type = "line" if chart_type == "line" else "bar"
        spec = {
            "title": chart_title,
            "mark": {"type": mark_type, "tooltip": True},
            "encoding": {
                "x": {"field": x_column, "type": "nominal", "sort": "-y"},
                "y": {"field": y_column, "type": "quantitative"},
                "tooltip": [
                    {"field": x_column, "type": "nominal"},
                    {"field": y_column, "type": "quantitative"}
                ]
            }
        }

    st.vega_lite_chart(
        chart_df,
        spec,
        use_container_width=True,
        key=f"chat_chart_{key_suffix}_{metrics.get('tool', 'result')}"
    )
    return True

def show_table_result(metrics: dict, key_suffix):
    if not metrics:
        return

    data = metrics.get("data") or {}
    records = data.get("records") or data.get("sample")
    if not records:
        return

    try:
        table_df = pd.DataFrame(records)
    except Exception:
        return

    if table_df.empty:
        return

    st.dataframe(
        table_df,
        use_container_width=True,
        hide_index=True,
        key=f"chat_table_{key_suffix}_{metrics.get('tool', 'result')}"
    )

def show_derived_dataset_actions(derived_dataset: dict, key_suffix):
    dataset_id = derived_dataset.get("dataset_id")
    filename = derived_dataset.get("filename", "derived_dataset.csv")
    operation_summary = derived_dataset.get("operation_summary")

    if not dataset_id:
        return

    st.info(f"Temporary derived dataset created: `{dataset_id}`")
    if operation_summary:
        st.caption(operation_summary)

    col1, col2, col3, col4 = st.columns(4)

    with col1:
        if st.button("Use in chat", key=f"use_derived_{key_suffix}_{dataset_id}"):
            st.session_state.active_dataset_id = dataset_id
            st.session_state.active_dataset_name = filename
            st.session_state.messages = []
            st.session_state.last_dataset_id = dataset_id
            st.success("Now chatting with the derived dataset.")
            st.rerun()

    with col2:
        try:
            data = api_client.download_file(dataset_id)
            st.download_button(
                label="Download CSV",
                data=data["content"],
                file_name=data["filename"],
                mime="text/csv",
                key=f"download_derived_{key_suffix}_{dataset_id}"
            )
        except Exception as e:
            st.caption(f"Download unavailable: {e}")

    with col3:
        if st.button("Save dataset", key=f"save_derived_{key_suffix}_{dataset_id}"):
            try:
                api_client.save_dataset(dataset_id)
                st.success("Dataset saved permanently.")
            except Exception as e:
                st.error(f"Save failed: {e}")

    with col4:
        if st.button("Discard", key=f"discard_derived_{key_suffix}_{dataset_id}"):
            try:
                api_client.delete_file(dataset_id)
                st.success("Temporary dataset discarded.")
            except Exception as e:
                st.error(f"Discard failed: {e}")
            st.rerun()
   
