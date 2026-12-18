(function () {
  const rows = [];

  document.addEventListener("DOMContentLoaded", init);

  async function init() {
    bindChrome();
    try {
      const response = await fetch("./data/latest.json", { cache: "no-store" });
      if (!response.ok) throw new Error("status");
      const data = await response.json();
      if (!data || !Array.isArray(data.holdings)) throw new Error("shape");
      render(data);
    } catch (_error) {
      document.getElementById("topline").textContent = "百分比資料暫時無法載入";
    }
  }

  function bindChrome() {
    document.getElementById("print").addEventListener("click", () => window.print());
    window.addEventListener("beforeprint", () => {
      document.querySelectorAll("details").forEach((item) => { item.open = true; });
    });
    document.getElementById("search").addEventListener("input", filterRows);
    document.getElementById("market").addEventListener("change", filterRows);
    document.getElementById("reset").addEventListener("click", () => {
      document.getElementById("search").value = "";
      document.getElementById("market").value = "";
      filterRows();
    });
    ["cash", "due", "reserve", "debt"].forEach((id) => {
      document.getElementById(id).addEventListener("input", cashCalc);
    });
  }

  function render(data) {
    const review = data.ark_review || {};
    const weights = data.market_weights_pct || {};
    const when = formatDay(data.as_of);
    document.title = "漢堡的方舟復盤｜" + when.dotted + "｜科技版";
    document.getElementById("topline").textContent = when.dotted + " · 漢堡的投資筆記 · 百分比版";
    document.getElementById("sideNote").innerHTML = "先看結構，再看價格。<br>先有風險預算，再談加碼。<br><br>股票快照 " + when.slash + "<br>Asia/Taipei<br><br>只顯示百分比與 K9<br>不含金額與現金";

    const twCount = data.holdings.filter((item) => item.market === "TW").length;
    const usCount = data.holdings.filter((item) => item.market === "US").length;
    document.getElementById("heroLead").textContent = (review.summary && review.summary.paragraphs && review.summary.paragraphs[0]) || "";
    const chips = document.getElementById("chips");
    chips.replaceChildren(chip("台股" + twCount + "檔"), chip("美股" + usCount + "檔"), chip("10段完整架構"));

    setMetric("kpiTw", pct(weights.TW, false), "");
    setMetric("kpiReturn", pct(data.portfolio_return_pct, true), signClass(data.portfolio_return_pct));
    const structure = review.structure || {};
    setMetric("kpiTop5", pct(structure.top5_weight_pct, false), "");
    document.getElementById("kpiTop1").textContent = "第一大 " + (structure.top1_symbol || "—") + " " + pct(structure.top1_weight_pct, false);
    document.getElementById("kpiRisk").textContent = (review.risk && review.risk.level) || "—";

    fillSummary(review);
    fillInventory(data, review, twCount, usCount);
    fillStructure(review);
    fillHoldings(review, twCount, usCount);
    fillRanks(review);
    fillQuestions(review);
    fillRisk(review);
    fillMacro(review);
    fillFinal(review);
    document.getElementById("conclusionText").textContent = review.conclusion || review.one_line || "—";
    document.getElementById("foot").innerHTML = "製作時間：" + when.full + "（Asia/Taipei）｜漢堡的方舟復盤。<br>僅顯示比例與指標，不含實際金額與現金部位。<br><a href=\"https://www.instagram.com/ark_hamburger_lai\">@ark_hamburger_lai</a>";
    filterRows();
  }

  function fillSummary(review) {
    const summary = review.summary || {};
    const paragraphs = summary.paragraphs || [];
    document.getElementById("s1Lead").textContent = paragraphs[0] || "";
    const body = document.getElementById("s1Body");
    body.replaceChildren();
    paragraphs.slice(1).forEach((text) => body.append(paragraph(text)));
    if (summary.takeaway) {
      const note = document.createElement("div");
      note.className = "note";
      const strong = document.createElement("strong");
      strong.textContent = "這次最重要的一句：";
      note.append(strong, document.createTextNode(summary.takeaway));
      body.append(note);
    }
    const cards = document.getElementById("s1Cards");
    const final = review.final || {};
    cards.replaceChildren(
      infoCard("第一順位｜先看拖累", (final.risks || [])[0] || "先看報酬貢獻最負的部位。"),
      infoCard("第二順位｜看結構", (review.structure && review.structure.paragraphs || [])[2] || "先看集中度與主題重疊。"),
      infoCard("第三順位｜再談加碼", (final.watch || [])[0] || "位階與邏輯都還在，才考慮加碼。")
    );
  }

  function fillInventory(data, review, twCount, usCount) {
    const weights = data.market_weights_pct || {};
    const intro = document.getElementById("s2Intro");
    intro.replaceChildren();
    ((review.inventory && review.inventory.paragraphs) || []).forEach((text) => intro.append(paragraph(text)));
    drawDonut(Number(weights.US) || 0, Number(weights.TW) || 0);
    const negatives = ((review.inventory && review.inventory.top_negative) || []).slice(0, 6);
    const worst = Math.max(...negatives.map((item) => Math.abs(Number(item.contribution_pct) || 0)), 0.01);
    const bars = document.getElementById("lossBars");
    bars.replaceChildren();
    negatives.forEach((item) => bars.append(barRow(item.symbol, Math.abs(item.contribution_pct) / worst * 100, pct(item.contribution_pct, true), "#52c9dd")));
    const body = document.getElementById("marketBody");
    body.replaceChildren(
      marketRow("台股", twCount, weights.TW, data.holdings.filter((item) => item.market === "TW")),
      marketRow("美股", usCount, weights.US, data.holdings.filter((item) => item.market === "US"))
    );
  }

  function fillStructure(review) {
    const structure = review.structure || {};
    document.getElementById("s3Lead").textContent = (structure.paragraphs || [])[0] || "";
    const themes = structure.themes || [];
    const max = Math.max(...themes.map((item) => Number(item.weight_pct) || 0), 0.01);
    const bars = document.getElementById("themeBars");
    bars.replaceChildren();
    themes.forEach((item) => bars.append(barRow(item.label, item.weight_pct / max * 100, pct(item.weight_pct, false), "#52c9dd")));
    const side = document.getElementById("s3Side");
    side.replaceChildren(heading("結構判定｜" + (structure.verdict_tag || "—")));
    (structure.paragraphs || []).slice(1).forEach((text) => side.append(paragraph(text)));
    const notes = document.getElementById("s3Notes");
    notes.replaceChildren();
    const risk = review.risk || {};
    if ((risk.leveraged || []).length) {
      const note = document.createElement("div");
      note.className = "note";
      const strong = document.createElement("strong");
      strong.textContent = "槓桿部位要分開看：";
      note.append(strong, document.createTextNode("權重合計 " + pct(risk.leveraged_weight_pct, false) + "。每日再平衡的槓桿，多日結果不會剛好是指數的兩倍。"));
      notes.append(note);
    }
  }

  function fillHoldings(review, twCount, usCount) {
    rows.length = 0;
    const list = review.holdings_review || [];
    document.getElementById("twSummary").textContent = "台股｜" + twCount + "檔";
    document.getElementById("usSummary").textContent = "美股｜" + usCount + "檔";
    document.getElementById("twBody").replaceChildren();
    document.getElementById("usBody").replaceChildren();
    list.forEach((item) => {
      const tr = holdingRow(item);
      rows.push(tr);
      document.getElementById(item.market === "US" ? "usBody" : "twBody").append(tr);
    });
  }

  function holdingRow(item) {
    const tr = document.createElement("tr");
    tr.dataset.code = item.symbol || "";
    tr.dataset.market = item.market === "US" ? "美股" : "台股";
    tr.dataset.theme = item.theme_label || "";
    tr.append(cell("標的", boldName(item.symbol, item.name)));
    tr.append(metricCell("權重", pct(item.weight_pct, false), ""));
    tr.append(metricCell("未實現報酬", pct(item.unrealized_return_pct, true), signClass(item.unrealized_return_pct)));
    tr.append(metricCell("報酬貢獻", pct(item.contribution_pct, true), signClass(item.contribution_pct)));
    tr.append(metricCell("K9", k9Text(item.k9), ""));
    const judge = document.createElement("td");
    judge.dataset.label = "位階／部位";
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = item.level_band || "位階不足";
    const size = document.createElement("small");
    size.textContent = (item.size_tier || "") + "。" + (item.size_note || "");
    judge.append(tag, size);
    tr.append(judge);
    const logic = document.createElement("td");
    logic.dataset.label = "邏輯與下一步";
    const title = document.createElement("b");
    title.textContent = (item.theme_label || "持股") + "｜" + (item.logic_status || "");
    const copy = document.createElement("p");
    copy.textContent = item.logic_note || "";
    logic.append(title, copy);
    tr.append(logic);
    return tr;
  }

  function fillRanks(review) {
    const ranks = review.ranks || {};
    paintRanks("rankAdjust", ranks.adjust_four, "四問");
    paintRanks("rankHigh", ranks.high_level, "留意");
    paintRanks("rankTheme", ranks.theme_no_edge, "不追");
    document.getElementById("s5Note").textContent = (ranks.paragraphs || []).join(" ");
  }

  function paintRanks(id, list, action) {
    const host = document.getElementById(id);
    host.replaceChildren();
    (list || []).forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "rank";
      const num = document.createElement("span");
      num.className = "num";
      num.textContent = String(index + 1);
      const body = document.createElement("span");
      const name = document.createElement("b");
      name.textContent = item.symbol || "—";
      body.append(name, document.createTextNode("｜權重 " + pct(item.weight_pct, false) + "，報酬 " + pct(item.unrealized_return_pct, true)));
      const small = document.createElement("small");
      small.textContent = item.reason || "";
      body.append(document.createElement("br"), small);
      const tag = document.createElement("span");
      tag.textContent = action;
      row.append(num, body, tag);
      host.append(row);
    });
    if (!(list || []).length) host.append(paragraph("這次沒有符合的持股。"));
  }

  function fillQuestions(review) {
    const host = document.getElementById("questions");
    host.replaceChildren();
    (review.four_questions || []).forEach((item) => {
      const card = document.createElement("div");
      card.className = "card";
      card.append(heading(item.symbol + "｜" + (item.name || "") + "｜" + (item.action || "")));
      const block = document.createElement("div");
      block.className = "question";
      [["1. 邏輯是否還在？", item.logic], ["2. 資金效率高不高？", item.efficiency], ["3. 是否有更適合的配置？", item.alternative], ["4. 續抱的風險與機會是否合理？", item.risk_reward]].forEach(([label, answer]) => {
        const p = document.createElement("p");
        const b = document.createElement("b");
        b.textContent = label;
        p.append(b, document.createElement("br"), document.createTextNode(answer || ""));
        block.append(p);
      });
      card.append(block);
      host.append(card);
    });
  }

  function fillRisk(review) {
    const risk = review.risk || {};
    document.getElementById("s7Lead").textContent = "目前風險水位：" + (risk.level || "—") + "。這只看已投入的持股結構，快照沒有外部現金。";
    const body = document.getElementById("s7Body");
    body.replaceChildren();
    (risk.paragraphs || []).forEach((text) => body.append(paragraph(text)));
    const leveraged = Number(risk.leveraged_weight_pct) || 0;
    const rest = Math.max(0, 100 - leveraged);
    const mild = -(rest * 0.10 + leveraged * 0.20);
    const hard = -(rest * 0.20 + leveraged * 0.40);
    const stress = document.getElementById("stressBody");
    stress.replaceChildren(
      stressRow("一般部位 −10%；槓桿 −20%", pct(mild, true), "單期示意。槓桿用兩倍近似，不是多日路徑。"),
      stressRow("一般部位 −20%；槓桿 −40%", pct(hard, true), "同步下跌的壓力測試，不是最壞情境。")
    );
  }

  function fillMacro(review) {
    const macro = review.macro || {};
    const signals = macro.signals || [];
    const plus = signals.filter((item) => item.score === "加分").map((item) => item.name).join("、") || "無";
    const minus = signals.filter((item) => item.score === "扣分").map((item) => item.name).join("、") || "無";
    const flow = document.getElementById("macroFlow");
    flow.replaceChildren(flowBox("已讀到的環境", "加分：" + plus + "。扣分：" + minus + "。"), arrow(), flowBox("傳到這個組合", "美股與半導體權重高時，費半、那斯達克與 VIX 比單一則新聞更直接。"), arrow(), flowBox("操作上怎麼改", macro.operation_impact || "不因為單一指數改方向。"));
    const grid = document.getElementById("macroGrid");
    grid.replaceChildren();
    signals.forEach((signal) => {
      const card = document.createElement("div");
      card.className = "card";
      card.append(heading(signal.name + "｜" + (signal.score || "中性")));
      card.append(paragraph(signal.note || "公開行情暫缺，這項先不納入判斷。"));
      if (signal.available) {
        const small = document.createElement("p");
        small.className = "small";
        small.textContent = "1日 " + pct(signal.change_1d_pct, true) + "｜5日 " + pct(signal.change_5d_pct, true) + (signal.cached ? "｜沿用上次" : "");
        card.append(small);
      }
      grid.append(card);
    });
    const notes = document.getElementById("macroNotes");
    notes.replaceChildren();
    (macro.notes || []).forEach((text) => {
      const note = document.createElement("div");
      note.className = "note";
      note.textContent = text;
      notes.append(note);
    });
  }

  function fillFinal(review) {
    const final = review.final || {};
    document.getElementById("finalGrid").replaceChildren(
      listCard("優勢", final.strengths),
      listCard("主要風險", final.risks),
      listCard("接下來最該看", final.watch)
    );
  }

  function filterRows() {
    const query = document.getElementById("search").value.trim().toLowerCase();
    const market = document.getElementById("market").value;
    let shown = 0;
    rows.forEach((row) => {
      const missMarket = market && row.dataset.market !== market;
      const missQuery = query && !row.textContent.toLowerCase().includes(query);
      row.hidden = Boolean(missMarket || missQuery);
      if (!row.hidden) shown += 1;
    });
    document.getElementById("count").textContent = "顯示" + shown + "／" + rows.length + "檔";
    document.getElementById("empty").style.display = shown ? "none" : "block";
  }

  function cashCalc() {
    const el = document.getElementById("cashResult");
    const values = ["cash", "due", "reserve", "debt"].map((id) => document.getElementById(id).value);
    if (values.some((value) => value.trim() === "" || !Number.isFinite(Number(value)) || Number(value) < 0)) {
      el.textContent = "尚未填齊或數值無效。數字只留在這台瀏覽器，不會傳送、不會儲存。";
      return;
    }
    const [cash, due, reserve, debt] = values.map(Number);
    const free = cash - due - reserve - debt;
    const shown = Math.round(free).toLocaleString("zh-TW");
    if (free < 0) {
      el.textContent = "依你剛輸入的數字，還少 " + shown.replace("-", "") + "。先處理交割、必要支出與借款，再考慮加碼。此結果只存在目前頁面，不會傳送、不會儲存。";
      return;
    }
    el.textContent = "依你剛輸入的數字，扣除指定項目後剩下 " + shown + "。這只是本機試算，不會傳送、不會儲存，也不代表可以加碼的額度。";
  }

  function drawDonut(us, tw) {
    const radius = 78;
    const circ = 2 * Math.PI * radius;
    const share = us / ((us + tw) || 1);
    document.getElementById("donutUs").setAttribute("stroke-dasharray", (circ * share).toFixed(2) + " " + circ.toFixed(2));
    document.getElementById("donutPct").textContent = pct(us, false);
    document.getElementById("donut").setAttribute("aria-label", "美股權重 " + pct(us, false) + "，台股權重 " + pct(tw, false));
    const legend = document.getElementById("donutLegend");
    legend.replaceChildren();
    legend.append(legendLine("#52c9dd", "美股 " + pct(us, false)));
    legend.append(legendLine("#efb86f", "台股 " + pct(tw, false)));
    const small = document.createElement("small");
    small.textContent = "持股權重分母，不含現金。";
    legend.append(small);
  }

  function marketRow(name, count, weight, list) {
    const up = list.filter((item) => Number(item.unrealized_return_pct) > 0);
    const down = list.filter((item) => Number(item.unrealized_return_pct) < 0);
    const tr = document.createElement("tr");
    [name, String(count), pct(weight, false), up.length + " 檔／" + pct(sum(up, "weight_pct"), false), down.length + " 檔／" + pct(sum(down, "weight_pct"), false)].forEach((text) => {
      const td = document.createElement("td");
      td.textContent = text;
      tr.append(td);
    });
    return tr;
  }

  function stressRow(name, impact, limit) {
    const tr = document.createElement("tr");
    const a = document.createElement("td");
    a.textContent = name;
    const b = document.createElement("td");
    b.className = "neg";
    b.textContent = impact;
    const c = document.createElement("td");
    c.textContent = limit;
    tr.append(a, b, c);
    return tr;
  }

  function barRow(label, width, value, color) {
    const row = document.createElement("div");
    row.className = "barrow";
    const name = document.createElement("span");
    name.textContent = label;
    const track = document.createElement("div");
    track.className = "track";
    const fill = document.createElement("i");
    fill.style.width = Math.max(0, Math.min(100, width)) + "%";
    fill.style.background = color;
    track.append(fill);
    const num = document.createElement("b");
    num.textContent = value;
    row.append(name, track, num);
    return row;
  }

  function infoCard(title, text) {
    const card = document.createElement("div");
    card.className = "card";
    card.append(heading(title), paragraph(text));
    return card;
  }

  function listCard(title, items) {
    const card = document.createElement("div");
    card.className = "card";
    card.append(heading(title));
    const list = document.createElement("ul");
    (items || []).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      list.append(li);
    });
    if (!(items || []).length) card.append(paragraph("這次沒有補充。"));
    else card.append(list);
    return card;
  }

  function flowBox(title, text) {
    const box = document.createElement("div");
    const b = document.createElement("b");
    b.textContent = title;
    box.append(b, document.createTextNode(text));
    return box;
  }

  function arrow() {
    const node = document.createElement("i");
    node.textContent = "→";
    return node;
  }

  function legendLine(color, text) {
    const p = document.createElement("p");
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = color;
    const strong = document.createElement("b");
    strong.textContent = text;
    p.append(dot, strong);
    return p;
  }

  function boldName(symbol, name) {
    const wrap = document.createDocumentFragment();
    const b = document.createElement("b");
    b.textContent = symbol || "—";
    const small = document.createElement("small");
    small.textContent = name || "";
    wrap.append(b, small);
    return wrap;
  }

  function cell(label, node) {
    const td = document.createElement("td");
    td.dataset.label = label;
    td.append(node);
    return td;
  }

  function metricCell(label, text, klass) {
    const td = document.createElement("td");
    td.dataset.label = label;
    if (klass) td.className = klass;
    td.textContent = text;
    return td;
  }

  function heading(text) {
    const node = document.createElement("h3");
    node.textContent = text;
    return node;
  }

  function paragraph(text) {
    const node = document.createElement("p");
    node.textContent = text;
    return node;
  }

  function chip(text) {
    const node = document.createElement("span");
    node.className = "chip";
    node.textContent = text;
    return node;
  }

  function setMetric(id, text, klass) {
    const node = document.getElementById(id);
    node.textContent = text;
    node.className = klass || "";
  }

  function pct(value, signed) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    const body = Math.abs(number) < 0.005 && number !== 0 ? number.toFixed(4) : number.toFixed(2);
    if (!signed) return body + "%";
    return (number > 0 ? "+" : "") + body + "%";
  }

  function signClass(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number === 0) return "";
    return number > 0 ? "pos" : "neg";
  }

  function k9Text(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(1) : "—";
  }

  function sum(list, key) {
    return list.reduce((total, item) => total + (Number(item[key]) || 0), 0);
  }

  function formatDay(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || "");
    if (!match) return { dotted: "日期未知", slash: "日期未知", full: "日期未知" };
    return {
      dotted: match[1] + "." + match[2] + "." + match[3],
      slash: match[1] + "/" + match[2] + "/" + match[3],
      full: match[1] + "-" + match[2] + "-" + match[3] + " " + match[4] + ":" + match[5],
    };
  }
})();
