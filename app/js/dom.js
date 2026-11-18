// Safe element building (phase 5c). Text from the API always goes through text nodes
// (textContent), never HTML parsing: claims, quotes, titles and the reporter's words can't inject
// markup. Styles go through the CSSOM (el.style), which the page's CSP allows; style attributes don't.

const SVG_NS = "http://www.w3.org/2000/svg";

function apply(el, attrs, svg) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.setAttribute("class", Array.isArray(v) ? v.filter(Boolean).join(" ") : v);
    else if (k === "style") {
      for (const [name, val] of Object.entries(v)) {
        if (name.startsWith("--")) el.style.setProperty(name, val); // custom properties need setProperty
        else el.style[name] = val;
      }
    }
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "text") el.textContent = String(v);
    else if (k === "value" && !svg) el.value = v;
    else if (k === "checked" && !svg) el.checked = Boolean(v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === undefined || c === null || c === false) continue;
    el.appendChild(typeof c === "object" ? c : document.createTextNode(String(c)));
  }
}

/** An HTML element: h("div", {class: "card"}, "text", child, [more]). */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  apply(el, attrs, false);
  append(el, children);
  return el;
}

/** An SVG element. */
export function s(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  apply(el, attrs, true);
  append(el, children);
  return el;
}

/** Append children, skipping null / undefined / false (the DOM's own append would add "null"). */
export function add(el, ...children) {
  append(el, children);
  return el;
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

/** Replace an element's children. */
export function mount(el, ...children) {
  clear(el);
  append(el, children);
  return el;
}

/** Text with one span highlighted (a claim's quoted span inside its source text). */
export function highlighted(text, span, cls = "hl") {
  if (!span || !(span.end > span.start)) return [text];
  return [
    text.slice(0, span.start),
    h("mark", { class: cls }, text.slice(span.start, span.end)),
    text.slice(span.end),
  ];
}
