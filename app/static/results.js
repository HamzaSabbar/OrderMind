// One renderer for read-only previews, stored versions and fresh opening-order runs.
(() => {
  const modal = document.querySelector("#results");
  const report = document.querySelector("#report");
  const unknown = "Unconfirmed";
  const count = v => v == null ? unknown : Number(v).toLocaleString("en-US",{maximumFractionDigits:8});
  const money = v => v == null ? unknown : Number(v).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2})+" MAD";
  const pct = v => v == null ? unknown : v+"%";
  const time = v => v?.slice(0,16).replace("T"," ");
  const words = v => v.replaceAll("_"," ").toLowerCase().replace(/^./, c => c.toUpperCase());
  const titles = {ACCEPT:"Accept", REVIEW:"Review", REJECT:"Reject", RENEGOTIATE:"Renegotiate", NEEDS_CLARIFICATION:"Needs clarification"};
  const feasible = v => v == null ? unknown : v ? "Feasible" : "Infeasible";
  function add(parent, tag, text, css) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (css) item.className = css;
    parent.append(item);
    return item;
  }
  function section(parent, title) {
    const block = add(parent,"section");
    add(block,"h3",title);
    return block;
  }
  function facts(parent, pairs) {
    const dl = add(parent,"dl");
    for (const [label, value] of pairs) {
      const item = add(dl,"div");
      add(item,"dt",label);
      add(item,"dd",value ?? unknown);
    }
  }
  function table(parent, columns, rows) {
    if (!rows.length) return;
    const wrap = add(parent,"div",null,"scroll-table");
    wrap.tabIndex = 0;
    const grid = add(wrap,"table");
    const header = add(add(grid,"thead"),"tr");
    columns.forEach(title => add(header,"th",title));
    const body = add(grid,"tbody");
    for (const row of rows) {
      const tr = add(body,"tr");
      row.forEach(value => add(tr,"td",value ?? unknown));
    }
  }
  function list(parent, title, entries) {
    if (!entries?.length) return;
    add(parent,"h4",title);
    const ul = add(parent,"ul");
    for (const entry of new Set(entries)) add(ul,"li",entry);
  }
  function inventory(parent,d,plan) {
    const s = section(parent,"Inventory & materials");
    facts(s,[["Available boxes",count(d.available_finished_stock)],["Stock used",count(d.finished_stock_used)],
      ["Boxes to make",count(d.quantity_to_manufacture)],["Starts with loss",count(d.production_starts)]]);
    if (d.quantity_to_manufacture === 0) add(s,"p","Finished stock covers this request. No new production is needed.");
    if (!plan) {
      if (d.production_starts) add(s,"p","The material breakdown is unavailable for this evaluation.");
      return;
    }
    table(s,["Finished stock bin","Boxes used","Allocated cost"],plan.finished_bins.map(b=>[b.item_id,count(b.quantity),money(b.cost_mad)]));
    if (!plan.materials.length) return;
    add(s,"p","Shortage is measured against opening stock. Firm receipts may arrive after the required date.");
    table(s,["Material","Unit","Required","Available","Shortage","After firm receipts"],plan.materials.map(m=>
      [m.material_id,m.unit,count(m.quantity),count(m.available_stock),count(m.opening_shortage),count(m.remaining_shortage)]));
  }
  function timeline(parent,schedule) {
    const s = section(parent,"Production timeline");
    const ops = schedule.operations;
    const slots = ops.flatMap(op=>op.segments);
    const minute = (date,clock) => Date.parse(date+"T"+clock+"Z")/60000;
    const start = seg => minute(seg.work_date,seg.start_time);
    const duration = seg => seg.setup_minutes + seg.run_minutes + seg.restoration_minutes;
    const first = Math.min(...slots.map(start));
    const last = Math.max(...slots.map(seg=>start(seg)+duration(seg)));
    const position = n => (100*n/(last-first))+"%";
    const stamp = n => time(new Date(n*60000).toISOString());
    add(s,"p","UTC · Gaps show pauses. Machine minutes include setup and restoration for the next job.");
    const chart = add(s,"div",null,"gantt");
    const axis = add(chart,"div",null,"axis-row");
    add(axis,"span",stamp(first));
    add(axis,"span",stamp(last));
    for (const op of ops) {
      const row = add(chart,"div",null,"machine");
      const label = add(row,"div");
      add(label,"strong",op.machine_id+" · "+op.operation);
      add(label,"small",op.segments.reduce((sum,x)=>sum+duration(x),0)+" min");
      const track = add(row,"div",null,"track");
      for (const seg of op.segments) {
        const bar = add(track,"span",null,seg.overtime_minutes ? "overtime" : "regular");
        bar.style.left = position(start(seg)-first);
        bar.style.width = position(duration(seg));
        bar.title = seg.work_date+" · "+seg.start_time+" – "+seg.end_time;
      }
    }
    add(chart,"p","Blue · regular time     /     Amber · overtime");
    table(s,["Machine","Date","Start","End","Setup","Run","Restore","Overtime","Slot"],slots.map(x=>
      [x.machine_id,x.work_date,x.start_time.slice(0,5),x.end_time.slice(0,5),x.setup_minutes,x.run_minutes,x.restoration_minutes,x.overtime_minutes,x.slot_id]));
    const supply = schedule.supply;
    const source = section(parent,"Material supply");
    facts(source,[["Materials ready",supply.ready_date],["Stock cost",money(supply.stock_cost_mad)],
      ["Inbound freight",money(supply.inbound_freight_mad)],["Landed inputs",money(supply.landed_cost_mad)]]);
    if (!supply.purchases.length) add(source,"p","No new purchase is needed for this schedule.");
    table(source,["Receipt","Supplier","Material","Used","Arrival"],supply.receipts.map(r=>
      [r.purchase_order_id,r.supplier_id,r.material_id,count(r.quantity_used)+" "+r.unit,r.expected_arrival_date]));
    for (const {quote:q,quantity_used} of supply.purchases) {
      add(source,"h4",q.supplier_name+" · "+q.material_id+" · "+q.quote_id);
      facts(source,[["Available",count(q.available_quantity)+" "+q.unit],["Minimum order",count(q.minimum_order_quantity)],
        ["Purchase",count(q.requested_quantity)],["Used",count(quantity_used)],["Arrival",q.expected_arrival_date],
        ["Total purchase",money(q.total_cost)],["Quote valid until",time(q.valid_until)+" UTC"]]);
    }
  }
  function offer(parent,d) {
    const q = d.quotation;
    const price = section(parent,"Commercial terms");
    facts(price,[["Selling price / box",money(d.unit_price ?? d.proposed_unit_price)],["Deliver by",d.last_delivery_date],
      ...(q ? [["Factory · "+words(q.factory_price_source),money(q.base_factory_unit_price)],
        ["Pricing",words(q.pricing_mode)],["Freight / box",money(q.freight_allowance_per_unit)],
        ["Suggested price",money(q.suggested_unit_price)],["Factory price floor",money(q.minimum_authorized_factory_price)],
        ["Within budget",q.within_budget == null ? unknown : q.within_budget ? "Yes" : "No"]] : [])]);
    if (d.schedule) timeline(parent,d.schedule);
    else if (d.quantity_to_manufacture !== 0) add(parent,"p","No production schedule recorded for these terms.");
    const delivery = d.delivery;
    const transport = section(parent,"Transport & receiving");
    if (!delivery) add(transport,"p","No verified shipment plan recorded for these terms.");
    else {
      facts(transport,[["Ready for full pickup",delivery.ready_for_full_pickup],["Last arrival",delivery.expected_delivery],
        ["Pallets",delivery.pallets_required],["Carrier cost",money(delivery.transportation_cost_mad)]]);
      for (const [index,shipment] of delivery.shipments.entries()) {
        const c = shipment.quote;
        add(transport,"h4","Drop "+(index+1)+" · "+c.carrier_name+" · "+c.origin+" → "+c.destination);
        facts(transport,[["Boxes",count(shipment.quantity)],["Pallets",c.quoted_pallets],["Pickup",c.pickup_date+" "+c.pickup_time.slice(0,5)],
          ["Arrival",c.expected_arrival+" "+c.arrival_time.slice(0,5)],["Unloaded",time(shipment.unloading_complete)],
          ["Carrier charge",money(c.transportation_cost)],["Quote",c.quote_id],["Valid until UTC",time(c.valid_until)]]);
      }
      list(transport,"Receiving requirements",delivery.receiving_requirements);
    }
    const costs = section(parent,"Financial breakdown");
    const labels = {finished_goods_mad:"Finished goods",raw_materials_mad:"Raw materials",procurement_freight_mad:"Inbound freight",
      machine_cost_mad:"Machine cost",labor_mad:"Regular labor",overtime_labor_mad:"Overtime labor",
      delivery_cost_charged_to_margin_mad:"Delivery charged to margin",penalties_mad:"Penalties"};
    if (d.cost_breakdown) {
      table(costs,["Variable costs","Amount excluding tax"],Object.entries(d.cost_breakdown).map(([k,v])=>[labels[k] || words(k),money(v)]));
      add(costs,"p","Totals use unrounded costs. Displayed amounts can differ by a centime.");
    }
    facts(costs,[["Revenue",money(d.revenue_mad)],["Variable costs",money(d.variable_cost_mad)],
      ["Contribution",money(d.contribution_margin_mad)],["Margin",pct(d.margin_ratio)]]);
    if (d.cost_floor_mad != null) facts(costs,[["Cost lower bound",money(d.cost_floor_mad)],["Maximum viable cost",money(d.maximum_viable_cost_mad)]]);
    list(costs,"Approvals required",d.required_approvals);
    if (d.evidence_ids?.length) {
      const refs = add(costs,"details");
      add(refs,"summary","Evidence references ("+d.evidence_ids.length+")");
      add(refs,"p",d.evidence_ids.join(" · "));
    }
  }
  function render(d,record,version,plan,source) {
    const page = document.createDocumentFragment();
    const top = section(page,source);
    add(top,"span",titles[d.recommendation],"badge "+d.recommendation);
    add(top,"p",d.justification);
    const request = version?.resolved_inputs?.request;
    const buyer = request?.customer;
    if (record) {
      add(top,"p","Saved "+time(record.created_at)+" UTC · Engine "+record.engine_version+
        " · Factory "+time(record.factory_snapshot)+" UTC");
      if (version) add(top,"p","Draft "+version.draft_id.slice(0,8)+" · Revision "+version.draft_revision+
        " · "+(buyer?.company_name || buyer?.customer_id || "Buyer unknown")+" · "+(request?.delivery?.destination || "Destination unknown"));
      else add(top,"p","Saved input details unavailable. Showing the recorded decision only.");
      const parent=version?.resolved_inputs?.scenario_source;
      if (parent) add(top,"p","Scenario based on evaluation "+parent.slice(0,8)+". The revision identifies the source draft.");
      const link=add(top,"a",parent ? "Compare with parent" : "Compare this evaluation","link");
      link.href=parent ? "/compare?a="+parent+"&b="+record.id : "/compare?a="+record.id;
    }
    facts(top,[["Product",d.product_id],["Boxes",count(d.quantity)],["Budget / box",money(d.max_unit_price)],
      ["Freight",d.shipping_included == null ? unknown : d.shipping_included ? "Included" : "Separate"],
      ["Commercial",feasible(d.commercial_feasibility)],["Production",feasible(d.production_feasibility)],
      ["Logistics",feasible(d.logistics_feasibility)],["Financial",feasible(d.financial_feasibility)]]);
    list(top,"Questions for the buyer",d.questions);
    list(top,"Constraints",d.constraints.map(words));
    list(top,"Required approvals",d.required_approvals);
    if (d.minimum_margin_percent != null) add(top,"p","Minimum margin "+pct(d.minimum_margin_percent));
    if (d.checked_through) add(top,"p","Availability checked through "+d.checked_through);
    add(top,"p","Independent evaluation. No resources reserved or approvals granted.");
    inventory(page,d,plan);
    const plans = [d,...d.alternatives];
    const controls = add(page,"div",null,"offers");
    const body = add(page,"div");
    function select(i) {
      Array.from(controls.children).forEach((button,n)=>button.setAttribute("aria-pressed",String(n===i)));
      body.replaceChildren();
      if (i) add(body,"p","Proposed changes · "+plans[i].changes.map(words).join(", "));
      offer(body,plans[i]);
    }
    plans.forEach((_,i)=>{
      const button = add(controls,"button",i ? "Revised offer "+i : "Original terms");
      button.onclick = () => select(i);
    });
    select(0);
    report.replaceChildren(page);
    modal.scrollTop = 0;
  }
  async function load(path,method="GET") {
    const response = await fetch(path,{method,cache:"no-store"});
    if (!response.ok) throw new Error();
    return response.json();
  }
  let serial = 0;
  window.showEvaluation = async ({decision,record,id,order}) => {
    const current = ++serial;
    report.textContent = order ? "Rechecking the opening order…" : "Loading evidence…";
    modal.showModal();
    try {
      if (id) record = await load("/api/evaluations/"+encodeURIComponent(id));
      if (record) decision = record.result;
      if (order) decision = await load("/orders/"+encodeURIComponent(order)+"/evaluate","POST");
      let version,plan;
      if (record) {
        version = await load("/api/versions/"+encodeURIComponent(record.version_id)).catch(()=>null);
        plan = version?.resolved_inputs?.inventory;
      } else if (decision.product_id && decision.production_starts) {
        plan = await load("/api/products/"+encodeURIComponent(decision.product_id)+"/inventory?quantity="+decision.quantity).catch(()=>null);
        if (plan?.production_starts !== decision.production_starts || plan?.available_finished_stock !== decision.available_finished_stock) plan = null;
      }
      if (current !== serial) return;
      const title = record ? "Saved evaluation · "+record.id.slice(0,8) : order ? order+" · Fresh evaluation" : "Unsaved preview";
      render(decision,record,version,plan,title);
    } catch {
      if (current === serial) report.textContent = "Could not display this evaluation. Check local services and reopen details.";
    }
  };
  document.querySelectorAll("[data-evaluation],[data-recheck]").forEach(button=>{
    button.onclick = () => window.showEvaluation({id:button.dataset.evaluation,order:button.dataset.recheck});
  });
})();
