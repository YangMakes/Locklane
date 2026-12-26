import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { createCanvas } from "@napi-rs/canvas";
import { JSDOM, VirtualConsole } from "jsdom";

// This harness evaluates the project's own generated report. It does not
// open a browser, mark remote events as user input, or load web content.
export function inspect(filename, portrait = false, hash = "") {
  const errors = [],
    downloads = [];
  let saved, url;
  const trace = readFileSync(filename, "utf8");
  const console = new VirtualConsole();
  console.on("jsdomError", (e) => errors.push(e));
  let pixels;
  const dom = new JSDOM(trace, {
    url: "https://locklane.test/" + hash,
    runScripts: "dangerously",
    virtualConsole: console,
    beforeParse(window) {
      window.HTMLCanvasElement.prototype.getBoundingClientRect = () => ({
        width: portrait ? 355 : 860,
      });
      window.HTMLCanvasElement.prototype.getContext = function () {
        if (!pixels || this.width !== pixels.width || this.height !== pixels.height) {
          pixels = createCanvas(this.width, this.height);
        }
        return pixels.getContext("2d");
      };
      window.URL.createObjectURL = (b) => {
        saved = b;
        url = "blob:https://locklane.test/trace";
        return url;
      };
      window.URL.revokeObjectURL = () => {};
      window.HTMLAnchorElement.prototype.click = function () {
        if (this.href === url) downloads.push({ name: this.download, file: saved });
      };
    },
  });
  const { window } = dom;
  const get = (sel) => window.document.querySelector(sel);
  return { dom, window, get, errors, downloads, canvas: () => pixels, close: () => window.close() };
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [file, output, hash = ""] = process.argv.slice(2);
  for (const vertical of [false, true]) {
    const page = inspect(file, vertical, hash);
    if (page.errors.length) throw page.errors[0];
    const c = page.canvas(),
      w = c.width / 2,
      h = c.height / 2;
    const out = createCanvas(w, h);
    out.getContext("2d").drawImage(c, 0, 0, w, h);
    writeFileSync(output + (vertical ? "-narrow" : "-wide") + ".png", out.toBuffer("image/png"));
    console.log(page.get("#edgeText").textContent);
    page.close();
  }
}
