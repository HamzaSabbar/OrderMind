(() => {
  const $ = id => document.getElementById(id);
  const a = $("a"), b = $("b"), form = $("scenario");
  const initial = new URLSearchParams(location.search);
  const cache = new Map();
  let left, right, generation = 0, requestId;
  const format = value => String(value).replaceAll("_"," ").toLowerCase().replace(/^./,c=>c.toUpperCase());
  const numeric = (n, digits=0) => Number(n).toLocaleString("en-US",{minimumFractionDigits:digits,maximumFractionDigits:digits});
  const label = (n,kind) => {
    if (n == null || n === "") return "—";
    if (typeof n === "boolean") return n ? "Yes" : "No";
    if (kind === "percent") return numeric(n,2)+"%";
    if (kind === "mad") return numeric(n,2);
    return kind === "number" ? numeric(n) : String(n);
  };
  function difference(x,y,kind) {
    if (x == null || y == null || x === "" || y === "") return "—";
    if (!kind) return x === y ? "Same" : "Changed";
    const dates = kind === "date";
    const delta = dates ? (Date.parse(y)-Date.parse(x))/86400000 : Math.round((Number(y)-Number(x))*100)/100;
    if (!Number.isFinite(delta)) return "—";
    return (delta>0 ? "+" : "") + numeric(delta,["percent","mad"].includes(kind)?2:0) +
      (dates ? " days" : kind === "percent" ? " pp" : "");
  }
  function values(item) {
    const d = item.decision, r = item.request, q=d.quotation, transport=d.delivery;
    const drops=transport?.shipments;
    return {
      "Request": [
        ["Recommendation",d.recommendation],
        ["Buyer",item.buyer],
        ["Product",d.product_id || r?.product?.description],
        ["Boxes",d.quantity,"number"],
        ["Destination",r?.delivery?.destination || item.city || drops?.[0]?.quote.destination],
        ["Deliver by",d.last_delivery_date,"date"],
        ["Budget / box",d.max_unit_price,"mad"],
        ["Freight included",d.shipping_included],
        ["Price basis",q?.pricing_mode || r?.commercial?.pricing_mode],
        ["Selling price / box",d.proposed_unit_price,"mad"]
      ],
      "Profitability · MAD":[
        ["Revenue",d.revenue_mad,"mad"],["Variable costs",d.variable_cost_mad,"mad"],
        ["Contribution",d.contribution_margin_mad,"mad"],["Margin",d.margin_ratio,"percent"],
        ["Minimum margin",d.minimum_margin_percent,"percent"],
        ["Commercial feasibility",d.commercial_feasibility],["Financial feasibility",d.financial_feasibility]
      ],
      "Production & delivery":[
        ["Stock used",d.finished_stock_used,"number"],["Boxes to make",d.quantity_to_manufacture,"number"],
        ["Production starts",d.production_starts,"number"],["Production feasible",d.production_feasibility],
        ["Overtime minutes",d.schedule?.overtime_minutes ?? (d.quantity_to_manufacture === 0 ? 0 : null),"number"],
        ["Delivery feasible",d.logistics_feasibility],["Shipments",drops?.length,"number"],
        ["Carrier cost",transport?.transportation_cost_mad,"mad"],["Arrival",d.expected_delivery,"date"]
      ],
      "Decision evidence":[
        ["Explanation",d.justification],["Constraints",d.constraints.map(format).join(" · ") || "None listed"],
        ["Approvals",d.required_approvals.join(" · ") || "None listed"],
        ["Questions",d.questions.join(" · ") || "None listed"],
        ["Revised offers",d.alternatives.length,"number"]
      ]
    };
  }
  function render() {
    const metrics = $("metrics");
    metrics.replaceChildren();
    const first=values(left), second=values(right);
    for (const [group,rows] of Object.entries(first)) {
      let heading = false;
      rows.forEach(([title,x,kind],index)=>{
        const y = second[group][index][1];
        const compareBuyer = title === "Buyer" && left.account && right.account;
        const same = compareBuyer ? left.account === right.account : label(x,kind) === label(y,kind);
        if ($("changes").checked && same) return;
        if (!heading) {
          const row = metrics.insertRow();
          row.className = "group";
          const cell = document.createElement("th");
          cell.colSpan = 4;
          cell.textContent = group;
          row.append(cell);
          heading=true;
        }
        const row = metrics.insertRow();
        if (!same) row.className="changed";
        const name=document.createElement("th");
        name.scope="row";
        name.textContent=title;
        row.append(name);
        for (const n of [x,y]) {
          const cell = row.insertCell();
          if (title === "Recommendation") {
            const badge=document.createElement("span");
            badge.className="badge "+n;
            badge.textContent=format(n);
            cell.append(badge);
          } else cell.textContent=label(n,kind);
        }
        row.insertCell().textContent=compareBuyer ? (same ? "Same" : "Changed") : difference(x,y,kind);
      });
    }
    if (!metrics.rows.length) {
      const cell=metrics.insertRow().insertCell();
      cell.colSpan=4;
      cell.textContent="No differences in the displayed measures.";
    }
    $("caption").textContent = left.draft && left.draft===right.draft ? "Versions of one request" : "Independent orders";
    $("matrix").hidden=false;
  }
  async function read(path,options={}) {
    const response=await fetch(path,{cache:"no-store",...options});
    if (!response.ok) {
      const data=await response.json().catch(()=>({}));
      const detail=data.detail;
      throw new Error(typeof detail==="string"?detail:detail?.[0]?.msg || "Unable to load the evaluation. Check local services.");
    }
    return response.json();
  }
  async function load(option) {
    if (!option?.value) return null;
    const key=option.value;
    if (cache.has(key)) return cache.get(key);
    let item;
    if (option.dataset.opening) {
      const decision=await read("/orders/"+encodeURIComponent(key)+"/evaluate",{method:"POST"});
      item={decision,buyer:option.dataset.buyer,account:option.dataset.account,city:option.dataset.city};
    } else {
      const record=await read("/api/evaluations/"+encodeURIComponent(key));
      const version=await read("/api/versions/"+record.version_id);
      const request=version.resolved_inputs.request;
      const buyer=request.customer;
      item={decision:record.result,record,request,draft:version.draft_id,
        account:buyer?.customer_id || buyer?.prospect_id,
        buyer:buyer?.company_name || version.resolved_inputs.context?.customer?.name || buyer?.customer_id};
    }
    cache.set(key,item);
    return item;
  }
  function url() {
    const params=new URLSearchParams();
    if (a.value) params.set("a",a.value);
    if (b.value) params.set("b",b.value);
    history.replaceState(null,"","/compare?"+params);
  }
  async function update(branch=false) {
    const step=++generation;
    url();
    form.hidden=true;
    $("matrix").hidden=true;
    $("parent").hidden=true;
    $("branch").disabled=true;
    $("swap").disabled=!(a.value && b.value);
    $("tip").hidden=false;
    if (a.value && a.value===b.value) {
      $("state").textContent="Choose two different evaluations.";
      return;
    }
    $("state").textContent="Loading results…";
    try {
      const items=await Promise.all([load(a.selectedOptions[0]),load(b.selectedOptions[0])]);
      if (step!==generation) return;
      [left,right]=items;
      $("branch").disabled=!left?.record;
      $("tip").hidden=Boolean(left?.record);
      const parent=a.selectedOptions[0]?.dataset.parent;
      if (parent) {
        $("parent").href="/compare?a="+parent+"&b="+a.value;
        $("parent").hidden=false;
      }
      $("state").textContent="";
      if (left && right) render();
      if (branch && left?.record) openForm();
    } catch (error) {
      if (step===generation) $("state").textContent=error.message;
    }
  }
  function mode() {
    $("manual").hidden=$("mode").value!=="MANUAL";
    $("price").disabled=$("manual").hidden;
    $("price").required=!$("manual").hidden;
  }
  function openForm() {
    const r=left.request, c=r.commercial;
    $("qty").value=r.quantity;
    $("date").value=r.delivery.deadline;
    $("when").value=r.delivery.deadline_type;
    $("budget").value=c.max_unit_price ?? "";
    $("freight").value=c.shipping_included==null?"":c.shipping_included?"yes":"no";
    $("mode").value=c.pricing_mode;
    $("price").value=c.proposed_unit_price ?? "";
    $("failure").textContent="";
    requestId=null;
    mode();
    form.hidden=false;
    $("qty").focus();
  }
  form.oninput=()=>{requestId=null;$("failure").textContent="";};
  $("mode").onchange=mode;
  $("branch").onclick=openForm;
  $("cancel").onclick=()=>form.hidden=true;
  $("swap").onclick=()=>{
    const prev=a.value;
    a.value=b.value;
    b.value=prev;
    update();
  };
  a.onchange=b.onchange=()=>update();
  $("changes").onchange=()=>{if (!$("matrix").hidden) render();};
  $("view-a").onclick=()=>window.showEvaluation(left);
  $("view-b").onclick=()=>window.showEvaluation(right);
  form.onsubmit=async event=>{
    event.preventDefault();
    if (form.querySelector("fieldset").disabled) return;
    const parent=a.value;
    requestId ??= crypto.randomUUID();
    const command={request_id:requestId,quantity:Number($("qty").value),
      deadline:$("date").value,deadline_type:$("when").value,
      max_unit_price:$("budget").value || null,pricing_mode:$("mode").value,
      proposed_unit_price:$("manual").hidden?null:$("price").value,
      shipping_included:$("freight").value===""?null:$("freight").value==="yes"};
    const controls=[a,b,$("branch"),$("swap"),...form.querySelectorAll("fieldset,button")];
    const disabled=controls.map(control=>control.disabled);
    controls.forEach(control=>control.disabled=true);
    $("failure").textContent="";
    $("state").textContent="Evaluating changed terms…";
    try {
      const saved=await read("/api/evaluations/"+parent+"/scenarios",{
        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(command)});
      location.assign("/compare?a="+parent+"&b="+saved.id);
    } catch (error) {
      $("failure").textContent=error.message+" Retry unchanged to reuse this request.";
      $("state").textContent="";
      controls.forEach((control,index)=>control.disabled=disabled[index]);
    }
  };
  a.value=initial.get("a") || "";
  b.value=initial.get("b") || "";
  if ((initial.get("a") && !a.value) || (initial.get("b") && !b.value)) {
    $("state").textContent="A selected result is unavailable. Choose a different evaluation.";
  } else update(initial.get("scenario")==="1");
})();
