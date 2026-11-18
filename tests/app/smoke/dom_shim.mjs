// A minimal DOM for rendering the views in Node (phase 5c smoke test; no npm packages).
// Enough for what app/js uses: elements, SVG elements, text nodes, attributes, dataset, style,
// events. Layout (getBoundingClientRect) is zero; elements are never "connected".

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  get firstChild() { return this.childNodes[0] || null; }
  appendChild(c) {
    if (c.parentNode) c.parentNode.removeChild(c);
    c.parentNode = this;
    this.childNodes.push(c);
    return c;
  }
  append(...cs) { for (const c of cs) this.appendChild(typeof c === "object" ? c : new Text(String(c))); }
  removeChild(c) { this.childNodes = this.childNodes.filter((x) => x !== c); c.parentNode = null; return c; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.childNodes = []; if (v !== "") this.appendChild(new Text(String(v))); }
  get isConnected() { return false; }
}

class Text extends Node {
  constructor(t) { super(); this.data = t; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}

class Style {
  setProperty(k, v) { this[k] = v; }
}

class Element extends Node {
  constructor(tag, ns) {
    super();
    this.tagName = tag.toUpperCase();
    this.namespaceURI = ns || "http://www.w3.org/1999/xhtml";
    this.attributes = {};
    this.dataset = {};
    this.style = new Style();
    this.listeners = {};
    this.value = "";
  }
  setAttribute(k, v) {
    if (k === "style") throw new Error("inline style attribute (blocked by the page's CSP)");
    this.attributes[k] = String(v);
  }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(type, f) { (this.listeners[type] ||= []).push(f); }
  async dispatch(type) {
    const ev = { type, target: this, preventDefault() {} };
    for (const f of this.listeners[type] || []) await f(ev);
  }
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  get classList() {
    const el = this;
    return {
      contains: (c) => (el.attributes.class || "").split(/\s+/).includes(c),
      toggle: (c, on) => {
        const set = new Set((el.attributes.class || "").split(/\s+/).filter(Boolean));
        if (on ?? !set.has(c)) set.add(c); else set.delete(c);
        el.attributes.class = [...set].join(" ");
      },
    };
  }
  /** Every descendant element matching a predicate (tests only). */
  findAll(pred) {
    const out = [];
    const walk = (n) => { for (const c of n.childNodes) if (c instanceof Element) { if (pred(c)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
}

const document = {
  createElement: (t) => new Element(t),
  createElementNS: (ns, t) => new Element(t, ns),
  createTextNode: (t) => new Text(t),
  getElementById: () => null,
  body: new Element("body"),
  activeElement: null,
};

globalThis.document = document;
globalThis.window = globalThis;
globalThis.requestAnimationFrame = (f) => setTimeout(f, 0);
globalThis.history = { replaceState() {} };
globalThis.location = { hash: "" };
globalThis.matchMedia = () => ({ matches: false });

export { Element, Text };
