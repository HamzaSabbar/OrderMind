(() => {
"use strict";
const $ = id => document.getElementById(id);
const form = $("intake");
const value = id => $(id).value.trim();
const number = id => value(id) === "" ? undefined : Number(value(id));
const boolean = id => value(id) === "" ? undefined : value(id) === "yes";
const selectBoolean = (id, flag) => $(id).value = flag == null ? "" : flag ? "yes" : "no";
const checked = name => Array.from(form.querySelectorAll('input[name="' + name + '"]:checked'), c => c.value);
const text = (id, content) => $(id).textContent = content || "";
const show = (id, visible) => $(id).hidden = !visible;
const present = amount => amount == null ? "Unconfirmed" : Number(amount).toFixed(2) + " MAD";
const deliveryFields = ["address","opens_at","closes_at","unloading_minutes","max_pallets_per_drop","notice_hours"];
const contactFields = ["company_name","contact_name","email","phone"];
const prospects = new Map(), products = new Map();
let saved = JSON.parse($("saved").textContent);
let profile, sites = [], price, priceToken = 0, dirty = false, busy = false;
let pendingEvaluation, displayedDecision;
const selection = () => value("kind") === "existing" ? value("account") : value("kind") === "saved" ? value("prospect") : "";
const delivered = () => (profile?.history || []).filter(row =>
  row.order_date <= (saved?.payload.received_at ? new Date(saved.payload.received_at).toISOString().slice(0,10) : form.dataset.date)
);
function sku() {
  if (value("resolution") === "EXPLICIT") return value("product_id");
  if (value("resolution") === "HISTORY") return delivered().find(h => h.history_id === value("history_id"))?.product_id;
  if (value("resolution") === "PREVIOUS_ORDER") return delivered()[0]?.product_id;
}
function options(id, placeholder, pairs) {
  const entries = pairs.map(([key,label]) => new Option(label,key));
  if (placeholder) entries.unshift(new Option(placeholder,""));
  $(id).replaceChildren(...entries);
}
function describe(id, entries) {
  $(id).replaceChildren();
  for (const [label, content] of entries) {
    const row = document.createElement("div");
    for (const [tag, item] of [["dt", label], ["dd", content]]) {
      const node = document.createElement(tag);
      node.textContent = item ?? "Unknown";
      row.append(node);
    }
    $(id).append(row);
  }
}
function lock(active) {
  busy = active;
  $("inputs").disabled = active;
  form.querySelectorAll("button").forEach(button => button.disabled = active);
}
function mark(id) {
  const field = $(id);
  if (field && field.getClientRects().length) {
    field.setAttribute("aria-invalid","true");
    field.focus();
    field.scrollIntoView({block:"center"});
  }
}
function problem(message, field) {
  text("message","");
  text("problem",message);
  $("problem").focus();
  if (field) mark(field);
}
async function api(path, body) {
  const response = await fetch("/api/" + path, {
    method:body ? "POST" : "GET", cache:"no-store",
    headers:body ? {"Content-Type":"application/json"} : {},
    body:body ? JSON.stringify(body) : undefined
  });
  const data = await response.json();
  if (!response.ok) {
    const issue = Array.isArray(data.detail) ? data.detail[0] : null;
    const field = issue?.loc?.at(-1);
    const message = issue ? String(field).replaceAll("_"," ") + " — " + issue.msg : data.detail;
    throw Object.assign(new Error(message || "OrderMind could not process this request."), {status:response.status,field});
  }
  return data;
}
async function list(resource) {
  const rows = [];
  while (true) {
    const page = await api(resource + "?limit=100&offset=" + rows.length);
    rows.push(...page);
    if (page.length < 100) return rows;
  }
}
function clearAddress() {
  for (const id of [...deliveryFields,"destination","appointment_required","access","other"]) $(id).value = "";
  $("new-site").querySelectorAll("input[type=checkbox]").forEach(c => c.checked = false);
}
function restoreAddress(delivery) {
  const details = delivery.receiving_site || {};
  $("destination").value = delivery.destination || "";
  for (const id of deliveryFields) $(id).value = details[id] ?? "";
  selectBoolean("appointment_required",details.appointment_required);
  const rules = new Set(details.vehicle_restrictions || []);
  $("access").value = details.vehicle_restrictions == null ? "" : rules.size ? "rules" : "none";
  form.querySelectorAll("[name=day]").forEach(c => c.checked = details.receiving_days?.includes(Number(c.value)) || false);
  form.querySelectorAll("[name=rule]").forEach(c => c.checked = rules.delete(c.value));
  $("other").value = [...rules].join("\n");
}
function selectKnown(id, key) {
  if (!key) return;
  $(id).value = key;
  if (value(id) !== key) throw new Error("A saved selection is unavailable. The draft is unchanged.");
}
async function loadBuyer(restore = false) {
  const existing = value("kind") === "existing";
  show("account-field",existing);
  show("prospect-field",value("kind") === "saved");
  show("new-buyer",value("kind") === "new");
  const id = selection();
  [profile, sites] = await Promise.all([
    existing && id ? api("customers/" + encodeURIComponent(id)) : null,
    id ? api("sites?" + (existing ? "customer_id=" : "prospect_id=") + encodeURIComponent(id)) : []
  ]);
  const contract = profile?.contract;
  text("buyer-info",existing ? profile ? [profile.buyer.city, profile.buyer.sector,
    "Priority " + (contract?.contractual_priority || profile.buyer.priority_level),
    contract ? "Contract " + contract.source_document + " · Changes require " + contract.approval_requirements : "Standard terms"
  ].join(" · ") : "Choose a customer to load their prices, delivered designs and receiving sites."
    : "A feasible first order requires commercial approval and stays in Review.");
  const history = delivered();
  options("history_id","Select a delivered order",history.map(h =>
    [h.history_id, [h.history_id,h.product_id,h.order_date,h.quantity.toLocaleString("en-US") + " boxes"].join(" · ")]));
  for (const option of $("resolution").options) {
    if (["HISTORY","PREVIOUS_ORDER"].includes(option.value)) option.disabled = !history.length;
  }
  const registered = profile?.registered_site;
  const choices = sites.map(s => [s.id,[s.city,s.conditions.address || "Saved site",s.id.slice(0,8)].join(" · ")]);
  if (registered) choices.unshift(["registered","Registered · " + registered.city]);
  choices.push(["new","New location"]);
  options("site",null,choices);
  clearAddress();
  const payload = restore ? saved?.payload : null;
  const delivery = payload?.delivery || {};
  if (restore && saved?.site_id) selectKnown("site",saved.site_id);
  else if (!registered || delivery.receiving_site || (delivery.destination &&
    delivery.destination.trim().toLowerCase() !== registered.city.toLowerCase())) {
    $("site").value = "new";
    restoreAddress(delivery);
  }
  if (restore && payload?.product) {
    const product = payload.product;
    selectKnown("resolution",product.resolution);
    selectKnown("history_id",product.history_id);
    if (["HISTORY","PREVIOUS_ORDER"].includes(value("resolution")) &&
        (!sku() || (product.product_id && sku() !== product.product_id) ||
        (value("resolution") === "PREVIOUS_ORDER" && product.history_id && history[0]?.history_id !== product.history_id))) {
      throw new Error("The stored design does not match this buyer’s deliveries. Check the draft before editing.");
    }
  } else if (["HISTORY","PREVIOUS_ORDER"].includes(value("resolution"))) {
    $("resolution").value = "EXPLICIT";
    $("product_id").value = "";
  }
  refreshPrice();
}
function siteData() {
  if (value("site") === "registered") return profile?.registered_site;
  return sites.find(s => s.id === value("site"));
}
function siteSummary(site) {
  if (!site) return "Leave unknown details blank. The engine can still check manufacturing when the product and terms allow it.";
  const c = site.conditions || site;
  const days = c.receiving_days || Array.from(c.weekday_mask || "", Number);
  const parts = [site.city, c.address, days.map(n => ["","Mon","Tue","Wed","Thu","Fri","Sat","Sun"][n]).join(" "),
    c.opens_at && c.closes_at ? c.opens_at.slice(0,5) + "–" + c.closes_at.slice(0,5) + " UTC" : "Hours unknown",
    c.unloading_minutes && c.unloading_minutes + " min unloading", c.max_pallets_per_drop && c.max_pallets_per_drop + " pallets per drop",
    c.appointment_required ? "Appointment · " + (c.notice_hours ?? "unknown") + " h notice" : "",
    c.delivery_restrictions || c.vehicle_restrictions?.join(", ")];
  return parts.filter(Boolean).join(" · ");
}
async function refreshPrice() {
  const token = ++priceToken;
  const product = products.get(sku());
  price = null;
  if (product && selection() && value("kind") === "existing") {
    price = {label:"Checking…"};
    render();
    try {
      const info = await api("customers/" + encodeURIComponent(selection()) + "/prices/" + encodeURIComponent(product.product_id));
      if (token !== priceToken) return;
      price = {label:info.source === "NEGOTIATED" ? "Negotiated" : "Standard", amount:info.negotiated_price ?? info.standard_price};
    } catch {
      if (token !== priceToken) return;
      price = {label:"Unavailable · verify terms"};
    }
  } else if (product && (value("kind") === "new" || selection())) {
    price = {label:"Standard", amount:product.standard_unit_price};
  }
  render();
}
function render() {
  const decision = displayedDecision;
  const mode = value("resolution");
  const product = products.get(sku());
  show("sku-field",mode === "EXPLICIT");
  show("history-field",mode === "HISTORY");
  show("description-field",["CUSTOM","UNRESOLVED"].includes(mode) || Boolean(saved?.payload.product?.description));
  text("product-info",mode === "CUSTOM" ? "This design requires technical review. No catalog price will be assumed."
    : product ? [product.product_id,product.name,product.cardboard_type,
      [product.length_mm,product.width_mm,product.height_mm].join(" × ") + " mm",
      product.boxes_per_pallet + " boxes per pallet"].join(" · ") : "");
  show("new-site",value("site") === "new");
  show("copy-site",Boolean(siteData()?.id));
  show("notice-field",boolean("appointment_required") === true);
  show("rules",value("access") === "rules");
  text("site-info",siteSummary(siteData()));
  const deadline = value("deadline");
  let last = "";
  if (deadline && value("deadline_type")) {
    const date = new Date(deadline + "T00:00:00Z");
    if (value("deadline_type") === "BEFORE") date.setUTCDate(date.getUTCDate()-1);
    last = date.toISOString().slice(0,10);
  }
  const outside = last && (last < form.dataset.date || last > form.dataset.cutoff);
  $("date-info").classList.toggle("warning",Boolean(outside));
  text("date-info",(last ? "Deliver by " + last + ". " : "") + (outside ? "Outside the simulation window. " : "") +
    "Transport departures covered through " + form.dataset.cutoff + ".");
  const manual = value("pricing_mode") === "MANUAL";
  show("override",manual);
  const freight = boolean("shipping_included");
  text("price-info", (manual ? "Your price replaces the suggested selling price. " : "") +
    (freight === true ? "Inclusive pricing adds verified delivery cost per box to the factory price. Preview to check the quote."
      : freight === false ? "Delivery is billed separately. The budget applies to the factory price."
      : "Choose how freight is billed to confirm the price."));
  const buyer = value("kind") === "existing" ? profile?.buyer.name :
    value("kind") === "new" ? value("company_name") : prospects.get(selection())?.company_name;
  const quantity = number("quantity");
  const city = siteData()?.city || value("destination");
  describe("summary",[
    ["Buyer",buyer || "Not selected"],["Product",sku() || (mode === "CUSTOM" ? "Technical review" : "Not selected")],
    ["Boxes",quantity?.toLocaleString("en-US")],["Destination",city || "Unknown"],["Deliver by",last || "Unknown"],
    ["Factory price",price?.amount ? present(price.amount) + " · " + price.label : price?.label],
    ["Selling price",decision ? present(decision.proposed_unit_price) :
      manual ? present(number("proposed_unit_price")) : freight === false ? present(price?.amount) : "Pending quote"]
  ]);
  text("revision",saved ? "Revision " + saved.revision : "New draft");
  const missing = [!buyer && "buyer", !quantity && "quantity", !last && "deadline",
    !sku() && mode !== "CUSTOM" && "product", !city && "destination", !number("max_unit_price") && "budget",
    freight == null && "freight terms", manual && !number("proposed_unit_price") && "selling price"].filter(Boolean);
  text("guidance",missing.length ? "Please confirm " + missing.join(", ") + "." :
    decision ? "" : "Preview to check feasibility, price and approvals.");
}
function address() {
  const details = {appointment_required:boolean("appointment_required")};
  for (const id of deliveryFields) {
    if (id === "notice_hours" && !details.appointment_required) continue;
    if (value(id)) details[id] = $(id).type === "number" ? number(id) : value(id);
  }
  const days = checked("day").map(Number);
  if (days.length) details.receiving_days = days;
  if (value("access") === "none") details.vehicle_restrictions = [];
  if (value("access") === "rules") {
    const rules = [...checked("rule"), ...value("other").split("\n").map(s => s.trim()).filter(Boolean)];
    if (rules.length) details.vehicle_restrictions = rules;
  }
  return details;
}
function readForm() {
  const existing = value("kind") === "existing";
  const fresh = value("kind") === "new";
  const site = siteData();
  const product = {resolution:value("resolution")};
  if (product.resolution === "EXPLICIT") product.product_id = sku() || undefined;
  if (product.resolution === "HISTORY") {
    if (value("history_id")) product.history_id = value("history_id");
    else product.resolution = "UNRESOLVED";
  }
  if (!$("description-field").hidden) product.description = value("description") || undefined;
  const commercial = {
    pricing_mode:value("pricing_mode"), max_unit_price:value("max_unit_price") || undefined,
    shipping_included:boolean("shipping_included"), currency:saved?.payload.commercial?.currency || "MAD"
  };
  if (commercial.pricing_mode === "MANUAL") commercial.proposed_unit_price = value("proposed_unit_price") || undefined;
  const delivery = {
    deadline:value("deadline") || undefined, deadline_type:value("deadline_type") || undefined,
    destination:site?.city || value("destination"), receiving_site:site ? undefined : address()
  };
  return {
    draft_id:saved?.id, expected_revision:saved?.revision,
    customer_id:existing ? selection() || undefined : undefined,
    prospect_id:!fresh && !existing ? selection() || undefined : undefined,
    new_prospect:fresh ? Object.fromEntries(contactFields.filter(value).map(id => [id,value(id)])) : undefined,
    site_id:site?.id, remember_site:!site && $("remember").checked,
    payload:{quantity:number("quantity"), product, commercial, delivery, received_at:saved?.payload.received_at || undefined}
  };
}
function validate(action) {
  for (const input of form.querySelectorAll("input")) {
    if (input.getClientRects().length && !input.validity.valid)
      return ["Check " + input.closest("label").textContent.trim().toLowerCase() + ". " + input.validationMessage,input.id];
  }
  if (value("kind") === "new" && !value("company_name")) return ["Enter a company name for the new prospect.","company_name"];
  if (action !== "preview" && value("site") === "new" && $("remember").checked) {
    if (!selection() && value("kind") !== "new") return ["Choose a buyer before saving a reusable site.","account"];
    if (!value("destination")) return ["Enter the city for the reusable site.","destination"];
  }
  if (action === "save") return;
  if (!selection() && value("kind") !== "new") return ["Choose a buyer to evaluate this order.",value("kind") === "saved" ? "prospect" : "account"];
  if (!number("quantity")) return ["Enter the number of boxes to evaluate.","quantity"];
  if (!value("deadline_type")) return ["Choose By or Before for the deadline.","deadline_type"];
  if (!value("deadline")) return ["Enter the requested delivery date.","deadline"];
  if (value("resolution") === "HISTORY" && !value("history_id")) return ["Select a delivered order or change the design source.","history_id"];
  if (value("pricing_mode") === "MANUAL" && !value("proposed_unit_price")) return ["Enter the selling price or select automatic pricing.","proposed_unit_price"];
}
function preview(data) {
  const buyer = data.customer_id ? {type:"EXISTING",customer_id:data.customer_id} :
    {type:"PROSPECT",prospect_id:data.prospect_id,
      company_name:data.new_prospect?.company_name ?? prospects.get(data.prospect_id).company_name};
  return api("requests/evaluate" + (data.site_id ? "?site_id=" + data.site_id : ""), {...data.payload,customer:buyer});
}
async function save(data) {
  // Older drafts can lack the automatic pricing mode shown in the editor.
  if (saved && !dirty && saved.payload.commercial?.pricing_mode === data.payload.commercial.pricing_mode) return;
  const draft = await api("intake/drafts",data);
  saved = draft;
  dirty = false;
  history.replaceState(null,"","/intake?draft=" + saved.id);
  text("message","Draft saved · revision " + draft.revision + ".");
  if (data.new_prospect) {
    const key = draft.prospect_id;
    prospects.set(key,data.new_prospect);
    $("prospect").add(new Option(data.new_prospect.company_name + " · " + key.slice(0,8),key));
    $("kind").value = "saved";
    $("prospect").value = key;
    show("new-buyer",false);
    show("prospect-field",true);
    for (const id of contactFields) $(id).value = "";
  }
  if (data.remember_site) {
    const {destination,receiving_site} = data.payload.delivery;
    sites.push({id:draft.site_id,city:destination,conditions:receiving_site});
    $("site").add(new Option(destination + " · " + draft.site_id.slice(0,8),draft.site_id));
    $("site").value = draft.site_id;
    clearAddress();
  }
  render();
}
function display(decision, stored, record = null) {
  $("details").onclick = () => window.showEvaluation({decision, record});
  displayedDecision = decision;
  render();
  const labels = {ACCEPT:"Accept", REVIEW:"Review", NEEDS_CLARIFICATION:"Needs clarification",
    RENEGOTIATE:"Renegotiate", REJECT:"Reject"};
  text("result-title",stored ? "Saved evaluation" : "Preview · unsaved");
  const badge = document.createElement("span");
  badge.className = "badge " + decision.recommendation;
  badge.textContent = labels[decision.recommendation];
  $("decision").replaceChildren(badge);
  text("reason",decision.justification);
  const feasible = flag => flag == null ? "Unconfirmed" : flag ? "Feasible" : "Infeasible";
  const quote = decision.quotation;
  const fields = [["Manufacturing",feasible(decision.production_feasibility)],
    ["Boxes to make",decision.quantity_to_manufacture?.toLocaleString("en-US")],
    ["Delivery",feasible(decision.logistics_feasibility)],["Expected arrival",decision.expected_delivery]];
  if (quote?.shipping_included) fields.push(["Freight per box",present(quote.freight_allowance_per_unit)]);
  if (quote?.pricing_mode === "MANUAL") fields.push(["Suggested price",present(quote.suggested_unit_price)]);
  fields.push(["Selling price",present(decision.proposed_unit_price)],["Margin",decision.margin_ratio == null ? "Unknown" : decision.margin_ratio + "%"]);
  describe("evidence",fields);
  $("questions").replaceChildren();
  const notes = new Set([...decision.questions,...decision.required_approvals]);
  if (decision.constraints.includes("TECHNICAL_REVIEW_REQUIRED")) notes.add("Technical review required for this design.");
  if (decision.constraints.includes("OUTSIDE_PLANNING_WINDOW")) notes.add("The deadline is outside the supported planning window.");
  for (const note of notes) {
    const li = document.createElement("li");
    li.textContent = note;
    $("questions").append(li);
  }
  show("history-link",stored);
  show("outcome",true);
  $("outcome").focus();
}
form.addEventListener("submit",async event => {
  event.preventDefault();
  if (busy) return;
  const action = event.submitter?.value || "save";
  displayedDecision = null;
  text("problem","");
  show("outcome",false);
  render();
  const invalid = validate(action);
  if (invalid) return problem(...invalid);
  const data = readForm();
  lock(true);
  let stage = action === "preview" ? "preview" : "save";
  let blocked = false;
  try {
    if (action === "preview") {
      text("message","Checking feasibility…");
      const result = await preview(data);
      text("message","Preview complete. No changes saved.");
      display(result,false);
      return;
    }
    text("message","Saving draft…");
    await save(data);
    if (action === "save") {
      text("message","Draft saved · revision " + saved.revision + ".");
      $("message").focus();
      return;
    }
    stage = "evaluate";
    pendingEvaluation ??= {expected_revision:saved.revision, request_id:crypto.randomUUID()};
    text("message","Draft saved. Evaluating revision " + saved.revision + "…");
    const record = await api("drafts/" + saved.id + "/evaluate",pendingEvaluation);
    pendingEvaluation = null;
    text("message","Draft and evaluation saved.");
    display(record.result,true,record);
  } catch (error) {
    const uncertain = !error.status || error.status >= 500;
    if (error.status === 409 || (stage === "save" && uncertain)) {
      blocked = true;
      show("reload",true);
      problem(error.status === 409 ? "This draft changed in another tab. Reload before saving again." :
        "Save unconfirmed. Check Drafts before retrying to avoid a duplicate.");
    } else {
      const prefix = stage === "evaluate" ? "Draft saved. " : "";
      problem(prefix + (uncertain ? (stage === "evaluate" ? "Evaluation unconfirmed. Retry unchanged to reuse this request." :
        "Preview failed. Check local services and retry.") : error.message),error.field);
    }
  } finally {
    if (!blocked) lock(false);
  }
});
form.addEventListener("keydown",event => {
  if (event.key === "Enter" && event.target.tagName === "INPUT") event.preventDefault();
});
$("copy-site").onclick = () => {
  const source = siteData();
  clearAddress();
  $("site").value = "new";
  restoreAddress({destination:source.city, receiving_site:source.conditions});
  $("site").dispatchEvent(new Event("input",{bubbles:true}));
  text("site-info","This copy belongs to the order. The original saved site stays unchanged.");
  $("destination").focus();
};
form.addEventListener("input",event => {
  dirty = true;
  displayedDecision = null;
  pendingEvaluation = null;
  text("message","");
  text("problem","");
  show("outcome",false);
  event.target.removeAttribute("aria-invalid");
  if (!["kind","account","prospect","resolution","product_id","history_id"].includes(event.target.id)) render();
});
form.addEventListener("change",async event => {
  const id = event.target.id;
  if (["kind","account","prospect"].includes(id)) {
    lock(true);
    text("message","Loading buyer details…");
    try {
      if (id === "kind") {
        $("account").value = "";
        $("prospect").value = "";
      }
      await loadBuyer();
      text("message","");
      lock(false);
    } catch (error) {
      problem("Unable to load this buyer. Reload to avoid using another buyer’s details.");
      show("reload",true);
    }
  } else if (["resolution","product_id","history_id"].includes(id)) refreshPrice();
});
window.addEventListener("beforeunload",event => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = true;
  }
});
async function init() {
  const [accounts, catalog, savedBuyers] = await Promise.all([list("customers"),list("products"),list("prospects")]);
  catalog.forEach(p => products.set(p.product_id,p));
  savedBuyers.forEach(p => prospects.set(p.id,p));
  options("account","Select a customer",accounts.map(a => [a.customer_id,a.customer_id + " · " + a.name]));
  options("product_id","Select a product",catalog.map(p => [p.product_id,p.product_id + " · " + p.name]));
  options("prospect","Select a prospect",savedBuyers.map(p => [p.id,p.company_name + " · " + p.id.slice(0,8)]));
  if (saved) {
    const {product,delivery,commercial,quantity} = saved.payload;
    if (commercial?.currency && commercial.currency !== "MAD") throw new Error("This editor only supports MAD. Draft unchanged.");
    $("kind").value = saved.prospect_id ? "saved" : "existing";
    selectKnown("account",saved.customer_id);
    selectKnown("prospect",saved.prospect_id);
    selectKnown("product_id",product?.product_id);
    $("description").value = product?.description || "";
    $("quantity").value = quantity ?? "";
    $("deadline").value = delivery?.deadline || "";
    $("deadline_type").value = delivery?.deadline_type || "";
    $("pricing_mode").value = commercial?.pricing_mode || (commercial?.proposed_unit_price ? "MANUAL" : "AUTOMATIC");
    selectBoolean("shipping_included",commercial?.shipping_included);
    for (const id of ["proposed_unit_price","max_unit_price"]) $(id).value = commercial?.[id] ?? "";
  }
  await loadBuyer(true);
  text("message","");
  lock(false);
}
init().catch(error => {
  problem(error.status || error instanceof TypeError ? "Could not load order details. Check local services and reload." : error.message);
  show("reload",true);
});
})();
