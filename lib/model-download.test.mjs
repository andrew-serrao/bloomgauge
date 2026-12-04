import assert from "node:assert/strict";
import test from "node:test";
import { downloadTag, readDownloadView } from "./model-download.ts";

test("reads the Mac view and names progress on the chip", () => {
  const view = readDownloadView({
    running: true,
    reason: null,
    run: {
      id: "a",
      model: "m",
      name: "M",
      status: "working",
      progress: 0.374,
      detail: "x",
    },
  });
  assert.equal(view.run.name, "M");
  assert.equal(downloadTag(view.run, "m"), "downloading 37%");
  assert.equal(downloadTag(view.run, "other"), null);
  assert.equal(
    downloadTag({ ...view.run, status: "failed" }, "m"),
    "download failed",
  );
  assert.equal(downloadTag({ ...view.run, status: "done" }, "m"), null);
  assert.equal(readDownloadView({ run: null }), null);
  assert.equal(readDownloadView({ running: false, run: { id: 1 } }).run, null);
});
