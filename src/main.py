from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import flet as ft
import httpx

BACKEND = os.getenv("RESEARCH_BACKEND", "http://localhost:8000")
ALLOWED_EXT = [
    "pdf",
    "docx",
    "xlsx",
    "pptx",
    "txt",
    "md",
    "markdown",
    "csv",
    "png",
    "jpg",
    "jpeg",
    "webp",
]
SAMPLE_DEBUG_MD = """# Mathematical Foundations for Computing: Benchmark Verification

## Abstract

This benchmark verifies equation rendering, table wrapping, and artifact export [S1-P01]. We evaluate algorithmic scaling across four input sizes using deterministic test suites.

## 1. Theoretical Complexity Model

For a directed graph $G = (V, E)$, breadth-first traversal executes in linear time relative to vertices and edges:

$$T(n) = \\alpha |V| + \\beta |E| \\leq O(V + E)$$

Where $\\alpha$ denotes vertex initialization overhead and $\\beta$ represents edge relaxation cost. Matrix multiplication for $k \\times k$ dense arrays scales at $O(k^3)$ with error tolerance $\\epsilon \\leq 0.01$.

## 2. Empirical Evaluation Matrix

| Algorithm Module | Theoretical Bound | Observed Runtime (s) | Peak Memory (MiB) | Verification Status |
| :--- | :--- | :--- | :--- | :--- |
| Adjacency-List BFS | $O(V + E)$ | 0.14 | 18.4 | Passed [S1-P01] |
| Dense Matrix Multiply | $O(k^3)$ | 0.38 | 42.1 | Passed [S1-P01] |
| Probabilistic Sampling | $O(n \\log n)$ | 0.09 | 12.0 | Passed |

## 3. Key Findings

- **Linear Scaling:** Execution time stayed below the $0.5\\text{ s}$ threshold across all 500 test cases.
- **Memory Efficiency:** Peak allocation remained under $64\\text{ MiB}$ without heap fragmentation.
"""


@dataclass
class AppState:
    providers: dict[str, dict] = field(default_factory=dict)
    job_id: str | None = None
    selected_files: list[ft.FilePickerFile] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    markdown: str = ""
    history: list[dict] = field(default_factory=list)
    busy: bool = False


async def main(page: ft.Page):
    state = AppState()

    page.title = "Research Solver"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.window.width = 1280
    page.window.height = 880
    page.window.min_width = 1024
    page.window.min_height = 740

    # Flet 1.0 Services
    file_picker = ft.FilePicker()
    url_launcher = ft.UrlLauncher()
    page.services.extend([file_picker, url_launcher])

    # Controls — Setup
    files_list_col = ft.Column(spacing=4)
    pick_btn = ft.Button(
        "Add source files",
        icon=ft.Icons.UPLOAD_FILE,
        on_click=lambda e: page.run_task(pick_files),
    )
    clear_files_btn = ft.TextButton(
        "Clear",
        on_click=lambda e: clear_files(),
    )

    assignment_input = ft.TextField(
        label="Messages / WhatsApp chat / assignment instructions",
        hint_text="Paste WhatsApp chat messages, doctor instructions, or leave blank if uploading files…",
        multiline=True,
        min_lines=4,
        max_lines=10,
    )

    provider_dd = ft.Dropdown(
        label="Provider",
        width=210,
        on_select=lambda e: sync_models(),
    )
    model_dd = ft.Dropdown(label="Model", width=280)
    degree_dd = ft.Dropdown(
        label="Degree level",
        value="master",
        width=200,
        options=[
            ft.DropdownOption(key="bachelor", text="Bachelor"),
            ft.DropdownOption(key="master", text="Master"),
            ft.DropdownOption(key="doctor", text="Doctor"),
        ],
    )

    docx_cb = ft.Checkbox(label="DOCX", value=True)
    pdf_cb = ft.Checkbox(label="PDF", value=True)
    pptx_cb = ft.Checkbox(label="PowerPoint", value=True)
    html_cb = ft.Checkbox(label="HTML", value=True)
    diagram_sw = ft.Switch(
        label="Generate conceptual diagram / code visual", value=True
    )

    start_btn = ft.Button(
        "Start research pipeline",
        icon=ft.Icons.PLAY_ARROW,
        on_click=lambda e: page.run_task(start_processing),
    )

    # Controls — Progress
    progress_bar = ft.ProgressBar(value=0, bar_height=10)
    status_text = ft.Text("Idle", size=14, weight=ft.FontWeight.W_500)
    log_col = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, height=220)

    # Controls — Results & Preview
    downloads = ft.Row(spacing=12, wrap=True)
    word_count_text = ft.Text("0 words", size=12, color=ft.Colors.GREY_600)
    md_preview = ft.Markdown(
        value="",
        selectable=True,
        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
    )

    # Controls — Revision Split View
    revision_md_preview = ft.Markdown(
        value="",
        selectable=True,
        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
    )
    chat_list = ft.ListView(expand=True, spacing=8, auto_scroll=True)
    chat_input = ft.TextField(
        hint_text="Ask for edits, deeper methodology, or section rewrites…",
        expand=True,
        on_submit=lambda e: page.run_task(send_chat),
    )
    send_btn = ft.Button(
        "Send",
        icon=ft.Icons.SEND,
        on_click=lambda e: page.run_task(send_chat),
    )

    # Helpers
    def refresh_file_list():
        files_list_col.controls.clear()
        if not state.selected_files:
            files_list_col.controls.append(
                ft.Text("No files selected", size=13, color=ft.Colors.GREY_600)
            )
        else:
            for f in state.selected_files:
                files_list_col.controls.append(
                    ft.Row(
                        [
                            ft.Icon(ft.Icons.INSERT_DRIVE_FILE, size=16),
                            ft.Text(f"{f.name} ({f.size:,} bytes)", size=13),
                        ],
                        spacing=8,
                    )
                )
        if files_list_col.page:
            files_list_col.update()

    def clear_files():
        state.selected_files.clear()
        refresh_file_list()

    def sync_models():
        provider = provider_dd.value
        models = state.providers.get(provider, {}).get("models", [])
        model_dd.options = [ft.DropdownOption(key=m, text=m) for m in models]
        model_dd.value = models[0] if models else None
        model_dd.update()

    async def load_providers():
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                resp = await client.get(f"{BACKEND}/providers")
                resp.raise_for_status()
                payload = resp.json()
                state.providers = payload.get("providers", payload)
                def_prov = payload.get("default_provider", "google")
                def_mod = payload.get("default_model")
        except Exception as exc:
            status_text.value = f"Backend unreachable: {exc}"
            status_text.update()
            return

        provider_dd.options = [
            ft.DropdownOption(key=name, text=name.title()) for name in state.providers
        ]
        provider_dd.value = (
            def_prov if def_prov in state.providers else next(iter(state.providers))
        )
        provider_dd.update()
        sync_models()
        if def_mod and any(opt.key == def_mod for opt in model_dd.options):
            model_dd.value = def_mod
            model_dd.update()

    async def pick_files():
        files = await file_picker.pick_files(
            allow_multiple=True,
            allowed_extensions=ALLOWED_EXT,
        )
        if not files:
            return
        state.selected_files.extend(files)
        refresh_file_list()

    def update_markdown_views(md: str):
        state.markdown = md
        words = len(md.split())
        word_count_text.value = f"{words:,} words"
        md_preview.value = md
        revision_md_preview.value = md
        word_count_text.update()
        md_preview.update()
        revision_md_preview.update()

    def append_bubble(author: str, body: str):
        is_user = author == "You"
        chat_list.controls.append(
            ft.Container(
                padding=12,
                border_radius=12,
                bgcolor=ft.Colors.BLUE_50 if is_user else ft.Colors.GREY_100,
                alignment=(
                    ft.Alignment.CENTER_RIGHT if is_user else ft.Alignment.CENTER_LEFT
                ),
                content=ft.Column(
                    [
                        ft.Text(
                            author,
                            size=11,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.GREY_600,
                        ),
                        ft.Text(body, selectable=True, size=13),
                    ],
                    spacing=4,
                ),
            )
        )
        chat_list.update()

    def finish_busy():
        state.busy = False
        start_btn.disabled = False
        start_btn.update()

    def build_download_buttons():
        downloads.controls.clear()
        for name in state.artifacts:
            downloads.controls.append(
                ft.Button(
                    f"Download {name}",
                    icon=ft.Icons.DOWNLOAD,
                    on_click=lambda e, n=name: page.run_task(save_artifact, n),
                )
            )
        downloads.update()

    async def save_artifact(filename: str):
        dest = await file_picker.save_file(file_name=filename)
        if not dest:
            return
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.get(
                    f"{BACKEND}/jobs/{state.job_id}/download/{filename}"
                )
                resp.raise_for_status()
                Path(dest).write_bytes(resp.content)
            status_text.value = f"Saved {filename} → {dest}"
        except Exception as exc:
            status_text.value = f"Save failed: {exc}"
        status_text.update()

    # Pipeline Execution
    async def start_processing():
        if state.busy:
            return
        if not state.selected_files and not (assignment_input.value or "").strip():
            status_text.value = (
                "Enter messages/instructions or attach at least one file/image."
            )
            status_text.update()
            jump_to(1)
            return

        formats = [
            name
            for name, cb in (
                ("docx", docx_cb),
                ("pdf", pdf_cb),
                ("pptx", pptx_cb),
                ("html", html_cb),
            )
            if cb.value
        ]
        if not formats:
            status_text.value = "Select at least one export format."
            status_text.update()
            jump_to(1)
            return

        upload_files = []
        for f in state.selected_files:
            p = Path(f.path)
            if p.exists():
                upload_files.append(("files", (f.name, p.read_bytes())))

        if not upload_files:
            status_text.value = "Selected files could not be read from disk."
            status_text.update()
            return

        state.busy = True
        start_btn.disabled = True
        start_btn.update()

        log_col.controls.clear()
        progress_bar.value = 0
        status_text.value = "Uploading source files…"
        progress_bar.update()
        status_text.update()
        log_col.update()
        jump_to(1)

        try:
            async with httpx.AsyncClient(timeout=180) as client:
                resp = await client.post(
                    f"{BACKEND}/upload",
                    files=upload_files,
                    data={
                        "provider": provider_dd.value,
                        "model": model_dd.value,
                        "degree": degree_dd.value,
                        "assignment": assignment_input.value or "",
                        "formats": ",".join(formats),
                        "diagrams": str(diagram_sw.value).lower(),
                    },
                )
                resp.raise_for_status()
                state.job_id = resp.json()["job_id"]
        except Exception as exc:
            status_text.value = f"Upload failed: {exc}"
            status_text.update()
            finish_busy()
            return

        page.run_task(stream_progress)

    async def stream_progress():
        url = f"{BACKEND}/jobs/{state.job_id}/stream"
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("GET", url) as resp:
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        pct = event.get("progress", 0)
                        step = event.get("step", "")

                        progress_bar.value = pct / 100
                        status_text.value = f"{step} — {pct}%"
                        log_col.controls.append(
                            ft.Text(
                                f"[{pct:>3}%] {step}", size=12, color=ft.Colors.GREY_700
                            )
                        )
                        progress_bar.update()
                        status_text.update()
                        log_col.update()

                        if step == "done":
                            await on_done()
                            return
                        if step == "error":
                            status_text.value = f"Pipeline Error: {event.get('error')}"
                            status_text.update()
                            finish_busy()
                            return
        except Exception as exc:
            status_text.value = f"Connection lost: {exc}"
            status_text.update()
            finish_busy()

    async def on_done():
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(f"{BACKEND}/jobs/{state.job_id}")
                resp.raise_for_status()
                payload = resp.json()
                state.artifacts = payload.get("artifacts", [])
                update_markdown_views(payload.get("markdown", ""))
        except Exception as exc:
            status_text.value = f"Failed to load results: {exc}"
            status_text.update()

        build_download_buttons()
        progress_bar.value = 1.0
        status_text.value = "Completed successfully."
        progress_bar.update()
        status_text.update()
        finish_busy()
        jump_to(2)

    # Chat & Revision
    async def send_chat():
        text = chat_input.value.strip()
        if not text or not state.job_id:
            return
        chat_input.value = ""
        chat_input.update()
        append_bubble("You", text)
        state.history.append({"role": "user", "content": text})

        try:
            async with httpx.AsyncClient(timeout=300) as client:
                resp = await client.post(
                    f"{BACKEND}/jobs/{state.job_id}/chat",
                    json={
                        "provider": provider_dd.value,
                        "model": model_dd.value,
                        "message": text,
                        "replace": False,
                    },
                )
                resp.raise_for_status()
                reply = resp.json()["reply"]
        except Exception as exc:
            append_bubble("System", f"Chat failed: {exc}")
            return

        state.history.append({"role": "assistant", "content": reply})
        append_bubble("Assistant", reply)

    async def apply_last_reply():
        last = next(
            (m["content"] for m in reversed(state.history) if m["role"] == "assistant"),
            None,
        )
        if not last or not state.job_id:
            return
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.patch(
                    f"{BACKEND}/jobs/{state.job_id}/document",
                    json={"markdown": last},
                )
                resp.raise_for_status()
                state.artifacts = resp.json().get("artifacts", [])
                update_markdown_views(last)
        except Exception as exc:
            append_bubble("System", f"Apply failed: {exc}")
            return
        build_download_buttons()
        append_bubble(
            "System", "Document updated and DOCX/PDF/PPTX exports regenerated."
        )

    # Views
    setup_view = ft.Column(
        [
            ft.Text(
                "1 · Configure Research Pipeline",
                theme_style=ft.TextThemeStyle.HEADLINE_SMALL,
            ),
            ft.Card(
                content=ft.Container(
                    padding=20,
                    content=ft.Column(
                        [
                            ft.Row([pick_btn, clear_files_btn], spacing=12),
                            files_list_col,
                            assignment_input,
                            ft.Divider(),
                            ft.Row([provider_dd, model_dd, degree_dd], spacing=16),
                            ft.Text("Export formats", weight=ft.FontWeight.BOLD),
                            ft.Row([docx_cb, pdf_cb, pptx_cb, html_cb], spacing=20),
                            diagram_sw,
                            ft.Row([start_btn], alignment=ft.MainAxisAlignment.END),
                        ],
                        spacing=14,
                    ),
                )
            ),
        ],
        spacing=16,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )

    progress_view = ft.Column(
        [
            ft.Text(
                "2 · Pipeline Execution", theme_style=ft.TextThemeStyle.HEADLINE_SMALL
            ),
            ft.Card(
                content=ft.Container(
                    padding=24,
                    content=ft.Column(
                        [
                            status_text,
                            progress_bar,
                            ft.Divider(),
                            ft.Text(
                                "Execution Log", size=12, weight=ft.FontWeight.BOLD
                            ),
                            log_col,
                        ],
                        spacing=12,
                    ),
                )
            ),
        ],
        spacing=16,
    )

    results_view = ft.Column(
        [
            ft.Row(
                [
                    ft.Text(
                        "3 · Research Output",
                        theme_style=ft.TextThemeStyle.HEADLINE_SMALL,
                    ),
                    word_count_text,
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
            ft.Card(
                content=ft.Container(
                    padding=16,
                    content=ft.Row(
                        [
                            downloads,
                            ft.Button(
                                "Open Revision Studio",
                                icon=ft.Icons.EDIT_NOTE,
                                on_click=lambda e: jump_to(3),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                )
            ),
            ft.Card(
                expand=True,
                content=ft.Container(
                    padding=20,
                    content=ft.Column(
                        [md_preview], scroll=ft.ScrollMode.AUTO, expand=True
                    ),
                ),
            ),
        ],
        spacing=12,
        expand=True,
    )

    chat_view = ft.Column(
        [
            ft.Row(
                [
                    ft.Text(
                        "4 · Revision Studio",
                        theme_style=ft.TextThemeStyle.HEADLINE_SMALL,
                    ),
                    ft.Row(
                        [
                            ft.Button(
                                "Apply last reply & rebuild exports",
                                icon=ft.Icons.SAVE,
                                on_click=lambda e: page.run_task(apply_last_reply),
                            ),
                            ft.TextButton(
                                "Back to Results", on_click=lambda e: jump_to(2)
                            ),
                        ],
                        spacing=8,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
            ft.Row(
                [
                    # Left: Live Document Preview
                    ft.Card(
                        expand=3,
                        content=ft.Container(
                            padding=16,
                            content=ft.Column(
                                [revision_md_preview],
                                scroll=ft.ScrollMode.AUTO,
                                expand=True,
                            ),
                        ),
                    ),
                    # Right: Revision Chat
                    ft.Card(
                        expand=2,
                        content=ft.Container(
                            padding=12,
                            content=ft.Column(
                                [
                                    chat_list,
                                    ft.Row([chat_input, send_btn], spacing=8),
                                ],
                                expand=True,
                            ),
                        ),
                    ),
                ],
                spacing=12,
                expand=True,
            ),
        ],
        spacing=12,
        expand=True,
    )

    # Controls — Debug Lab (View 5)
    debug_md_input = ft.TextField(
        label="Debug Markdown Payload (edit freely to test math, tables, and formatting)",
        value=SAMPLE_DEBUG_MD,
        multiline=True,
        min_lines=14,
        max_lines=20,
        text_style=ft.TextStyle(font_family="monospace", size=12),
    )
    debug_diagram_sw = ft.Switch(label="Include sample Graphviz diagram", value=True)
    debug_status = ft.Text(
        "Ready for instant artifact test.", size=13, color=ft.Colors.GREY_700
    )

    async def run_instant_artifact_test():
        formats = [
            name
            for name, cb in (("docx", docx_cb), ("pdf", pdf_cb), ("pptx", pptx_cb))
            if cb.value
        ]
        if not formats:
            debug_status.value = "Select at least one export format in Setup first."
            debug_status.update()
            return

        debug_status.value = "Rendering DOCX/PDF/PPTX artifacts…"
        debug_status.update()

        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{BACKEND}/debug/test-artifacts",
                json={
                    "markdown": debug_md_input.value,
                    "formats": formats,
                    "diagrams": debug_diagram_sw.value,
                },
            )
            resp.raise_for_status()
            payload = resp.json()

        state.job_id = payload["job_id"]
        state.artifacts = payload.get("artifacts", [])
        update_markdown_views(payload.get("markdown", ""))
        build_download_buttons()
        debug_status.value = (
            f"Rendered {len(state.artifacts)} artifacts (Job {state.job_id[:8]})."
        )
        debug_status.update()
        jump_to(2)

    async def run_mock_llm_pipeline():
        if state.busy:
            return
        formats = [
            name
            for name, cb in (("docx", docx_cb), ("pdf", pdf_cb), ("pptx", pptx_cb))
            if cb.value
        ]
        if not formats:
            debug_status.value = "Select at least one export format in Setup first."
            debug_status.update()
            return

        state.busy = True
        start_btn.disabled = True
        start_btn.update()

        log_col.controls.clear()
        progress_bar.value = 0
        status_text.value = "Uploading synthetic debug brief…"
        progress_bar.update()
        status_text.update()
        log_col.update()
        jump_to(1)

        async with httpx.AsyncClient(timeout=180) as client:
            resp = await client.post(
                f"{BACKEND}/upload",
                files={
                    "files": (
                        "debug_assignment_brief.md",
                        debug_md_input.value.encode("utf-8"),
                    )
                },
                data={
                    "provider": provider_dd.value,
                    "model": model_dd.value,
                    "degree": degree_dd.value,
                    "assignment": assignment_input.value
                    or "Analyze the benchmark data and write a short research report.",
                    "formats": ",".join(formats),
                    "diagrams": str(debug_diagram_sw.value).lower(),
                },
            )
            resp.raise_for_status()
            state.job_id = resp.json()["job_id"]

        page.run_task(stream_progress)

    debug_view = ft.Column(
        [
            ft.Row(
                [
                    ft.Text(
                        "5 · Debug Lab (Pre-Upload Test Harness)",
                        theme_style=ft.TextThemeStyle.HEADLINE_SMALL,
                    ),
                    ft.TextButton(
                        "Reset Sample",
                        icon=ft.Icons.RESTORE,
                        on_click=lambda e: (
                            setattr(debug_md_input, "value", SAMPLE_DEBUG_MD),
                            debug_md_input.update(),
                        ),
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
            ft.Card(
                content=ft.Container(
                    padding=20,
                    content=ft.Column(
                        [
                            ft.Text(
                                "Test DOCX/PDF/PPTX layout, LaTeX equations, tables, and live Markdown preview "
                                "instantly without uploading files or spending LLM tokens.",
                                size=13,
                                color=ft.Colors.GREY_700,
                            ),
                            debug_md_input,
                            ft.Row(
                                [
                                    debug_diagram_sw,
                                    ft.Row(
                                        [
                                            ft.OutlinedButton(
                                                "Run Full LLM Pipeline with Sample",
                                                icon=ft.Icons.SCIENCE,
                                                on_click=lambda e: page.run_task(
                                                    run_mock_llm_pipeline
                                                ),
                                            ),
                                            ft.Button(
                                                "Instant Render → Results",
                                                icon=ft.Icons.BOLT,
                                                on_click=lambda e: page.run_task(
                                                    run_instant_artifact_test
                                                ),
                                            ),
                                        ],
                                        spacing=12,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            debug_status,
                        ],
                        spacing=14,
                    ),
                )
            ),
        ],
        spacing=16,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )

    views = [setup_view, progress_view, results_view, chat_view, debug_view]
    for v in views:
        v.visible = False
    views[0].visible = True

    content_col = ft.Column(views, expand=True, spacing=0)

    def jump_to(index: int):
        for i, v in enumerate(views):
            v.visible = i == index
        content_col.update()
        rail.selected_index = index
        rail.update()

    rail = ft.NavigationRail(
        selected_index=0,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=105,
        destinations=[
            ft.NavigationRailDestination(icon=ft.Icons.TUNE, label="Setup"),
            ft.NavigationRailDestination(icon=ft.Icons.HOURGLASS_TOP, label="Progress"),
            ft.NavigationRailDestination(icon=ft.Icons.DESCRIPTION, label="Results"),
            ft.NavigationRailDestination(icon=ft.Icons.EDIT_NOTE, label="Revision"),
            ft.NavigationRailDestination(icon=ft.Icons.BUG_REPORT, label="Debug Lab"),
        ],
        on_change=lambda e: jump_to(e.control.selected_index),
    )

    page.add(
        ft.Row(
            [
                rail,
                ft.VerticalDivider(width=1),
                ft.Container(content=content_col, expand=True, padding=20),
            ],
            expand=True,
        )
    )
    refresh_file_list()
    page.run_task(load_providers)


if __name__ == "__main__":
    ft.run(main)
