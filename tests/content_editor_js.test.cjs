const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function editorUpload(responses) {
    let onChange;
    const inserted = [];
    const requests = [];
    const button = { disabled: false };
    const submit = { disabled: false };
    const notice = {
        setAttribute() {},
        remove() {
            this.removed = true;
        },
    };
    const picker = {
        files: [{ name: "step-one.png" }, { name: "step-two.png" }],
        addEventListener(event, handler) {
            onChange = handler;
        },
        click() {},
    };
    const form = {
        dataset: { imageUploadUrl: "/news/images/upload/" },
        elements: { csrfmiddlewaretoken: { value: "csrf-token" } },
        querySelector() {
            return submit;
        },
    };
    const surface = {
        contentEditable: "true",
        after() {},
        focus() {},
    };
    const context = {
        gettext: (text) => text,
        document: {
            createElement(tag) {
                return tag === "input" ? picker : notice;
            },
        },
        FormData: class {
            append(name, file) {
                this.file = file;
            }
        },
        async fetch(url, options) {
            requests.push({ url, options });
            return responses.shift();
        },
    };
    context.globalThis = context;
    const source = fs.readFileSync(
        `${__dirname}/../src/ephios_content/static/content/content-editor.js`,
        "utf8"
    );
    vm.runInNewContext(source, context);
    context.ephiosContentEditor.uploadEditorImages({
        form,
        button,
        surface,
        textarea: null,
        sourceMode: false,
        insertHtml(snippet, meta) {
            inserted.push({ snippet, ...meta });
        },
    });
    return { run: () => onChange(), inserted, requests, surface, button, submit, notice, picker };
}

test("the toolbar uploads several images and inserts each in order", async () => {
    const ui = editorUpload([
        { ok: true, json: async () => ({ url: "/content/images/1/" }) },
        { ok: true, json: async () => ({ url: "/content/images/2/" }) },
    ]);
    assert.equal(ui.picker.multiple, true);
    await ui.run();
    assert.deepEqual(
        ui.inserted.map((item) => item.url),
        ["/content/images/1/", "/content/images/2/"]
    );
    assert.equal(ui.requests[0].options.headers["X-CSRFToken"], "csrf-token");
    assert.equal(ui.surface.contentEditable, "true");
    assert.equal(ui.button.disabled, false);
    assert.equal(ui.submit.disabled, false);
    assert.equal(ui.notice.removed, true);
});

test("a failed upload does not insert a broken picture or leave the form disabled", async () => {
    const ui = editorUpload([{ ok: false, json: async () => ({ error: "Storage is full." }) }]);
    await ui.run();
    assert.equal(ui.inserted.length, 0);
    assert.equal(ui.notice.textContent, "Storage is full.");
    assert.equal(ui.surface.contentEditable, "true");
    assert.equal(ui.button.disabled, false);
    assert.equal(ui.submit.disabled, false);
});
