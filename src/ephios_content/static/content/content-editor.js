(function () {
    "use strict";

    function t(text) {
        return typeof gettext === "function" ? gettext(text) : text;
    }

    function escapeAttr(value) {
        return String(value)
            .replace(/&/g, "&amp;")
            .replace(/"/g, "&quot;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;");
    }

    function normalizeMarkup(html) {
        return html
            .replace(/<b>/gi, "<strong>")
            .replace(/<\/b>/gi, "</strong>")
            .replace(/<i>/gi, "<em>")
            .replace(/<\/i>/gi, "</em>");
    }

    async function uploadEditorImages({ form, button, surface, textarea, sourceMode, insertHtml }) {
        const picker = document.createElement("input");
        picker.type = "file";
        picker.accept = "image/png,image/jpeg,image/webp,image/gif";
        picker.multiple = true;

        picker.addEventListener(
            "change",
            async () => {
                if (!picker.files || !picker.files.length) return;
                const submit = form.querySelector('[type="submit"]');
                button.disabled = true;
                if (submit) submit.disabled = true;
                if (surface) surface.contentEditable = "false";

                const notice = document.createElement("p");
                notice.setAttribute("role", "status");
                notice.className = "small text-body-secondary mt-2 mb-0";
                notice.textContent = t("Uploading pictures…");
                const anchor = surface || textarea;
                if (anchor && anchor.after) anchor.after(notice);

                try {
                    for (const file of picker.files) {
                        const data = new FormData();
                        data.append("image", file);
                        const response = await fetch(form.dataset.imageUploadUrl, {
                            method: "POST",
                            body: data,
                            headers: {
                                "X-CSRFToken": form.elements.csrfmiddlewaretoken.value,
                            },
                        });
                        const result = await response.json();
                        if (!response.ok) {
                            throw new Error(result.error || t("Picture upload failed."));
                        }
                        const snippet = `<img src="${escapeAttr(result.url)}" alt="${escapeAttr(file.name)}"><p></p>`;
                        insertHtml(snippet, { url: result.url, alt: file.name, sourceMode });
                    }
                    notice.remove();
                } catch (error) {
                    notice.className = "small text-danger mt-2 mb-0";
                    notice.textContent = error.message;
                } finally {
                    button.disabled = false;
                    if (submit) submit.disabled = false;
                    if (surface) {
                        surface.contentEditable = "true";
                        if (!sourceMode && surface.focus) surface.focus();
                    }
                }
            },
            { once: true }
        );
        picker.click();
        return picker;
    }

    function initEditor(container) {
        const textarea = container.querySelector(".content-editor-textarea");
        const surface = container.querySelector(".content-editor-surface");
        const toolbar = container.querySelector(".content-editor-toolbar");
        const form = container.closest("form");
        if (!textarea || !surface || !toolbar || !form) return;

        let sourceMode = false;
        let savedRange = null;

        surface.innerHTML = textarea.value || "";
        textarea.classList.add("d-none");
        surface.classList.remove("d-none");

        function syncToTextarea() {
            if (!sourceMode) {
                textarea.value = normalizeMarkup(surface.innerHTML);
            }
        }

        function saveSelection() {
            const selection = window.getSelection();
            if (selection && selection.rangeCount > 0) {
                const range = selection.getRangeAt(0);
                if (surface.contains(range.commonAncestorContainer)) {
                    savedRange = range.cloneRange();
                }
            }
        }

        function restoreSelection() {
            surface.focus();
            if (savedRange) {
                const selection = window.getSelection();
                selection.removeAllRanges();
                selection.addRange(savedRange);
            }
        }

        function insertHtmlSnippet(snippet) {
            if (sourceMode) {
                const start = textarea.selectionStart ?? textarea.value.length;
                const end = textarea.selectionEnd ?? textarea.value.length;
                textarea.value =
                    textarea.value.slice(0, start) + snippet + textarea.value.slice(end);
                textarea.selectionStart = textarea.selectionEnd = start + snippet.length;
                surface.innerHTML = textarea.value;
                return;
            }
            restoreSelection();
            document.execCommand("insertHTML", false, snippet);
            saveSelection();
            syncToTextarea();
        }

        surface.addEventListener("input", syncToTextarea);
        surface.addEventListener("keyup", saveSelection);
        surface.addEventListener("mouseup", saveSelection);
        surface.addEventListener("blur", () => {
            saveSelection();
            syncToTextarea();
        });
        form.addEventListener("submit", syncToTextarea);

        toolbar.addEventListener("click", (event) => {
            const button = event.target.closest("button[data-editor-action]");
            if (!button) return;
            event.preventDefault();
            const action = button.dataset.editorAction;

            if (action === "toggle-source") {
                if (sourceMode) {
                    surface.innerHTML = textarea.value;
                    textarea.classList.add("d-none");
                    surface.classList.remove("d-none");
                    sourceMode = false;
                    button.classList.remove("active");
                } else {
                    syncToTextarea();
                    surface.classList.add("d-none");
                    textarea.classList.remove("d-none");
                    sourceMode = true;
                    button.classList.add("active");
                    textarea.focus();
                }
                return;
            }

            if (action === "upload-image") {
                saveSelection();
                uploadEditorImages({
                    form,
                    button,
                    surface,
                    textarea,
                    sourceMode,
                    insertHtml: insertHtmlSnippet,
                });
                return;
            }

            if (sourceMode) return;
            restoreSelection();

            if (action === "block") {
                document.execCommand("formatBlock", false, `<${button.dataset.editorValue}>`);
            } else if (action === "command") {
                document.execCommand(button.dataset.editorValue, false, null);
            } else if (action === "link") {
                const href = window.prompt(t("Link URL (https://, mailto:, tel:)"));
                if (href && /^(https?:|mailto:|tel:|\/)/i.test(href.trim())) {
                    document.execCommand("createLink", false, href.trim());
                }
            } else if (action === "table") {
                insertHtmlSnippet(
                    "<table><thead><tr><th><p></p></th><th><p></p></th></tr></thead>" +
                        "<tbody><tr><td><p></p></td><td><p></p></td></tr></tbody></table><p></p>"
                );
                return;
            }
            saveSelection();
            syncToTextarea();
        });
    }

    if (typeof document !== "undefined" && document.addEventListener) {
        document.addEventListener("DOMContentLoaded", () => {
            document.querySelectorAll("[data-content-editor]").forEach(initEditor);
        });
    }

    if (typeof globalThis !== "undefined") {
        globalThis.ephiosContentEditor = { uploadEditorImages, initEditor };
    }
})();
