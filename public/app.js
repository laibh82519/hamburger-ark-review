(function () {
  const state = {
    market: "ALL",
    query: "",
    sortKey: "weight_pct",
    sortDir: "desc",
    data: null,
    bound: false,
  };

  document.addEventListener("DOMContentLoaded", init);

  async function init() {
    const status = document.getElementById("load-state");
    try {
      const response = await fetch("./data/latest.json", { cache: "no-store" });
      if (!response.ok) throw new Error("status");
      const data = await response.json();
      if (!data || !Array.isArray(data.holdings)) throw new Error("shape");
      state.data = data;
      bind();
      render();
      status.hidden = true;
    } catch (_error) {
      status.hidden = false;
      status.textContent = "百分比資料暫時無法載入。";
    }
  }

  function bind() {
    if (state.bound) return;
    state.bound = true;
    document.querySelectorAll("[data-market]").forEach((button) => {
      button.addEventListener("click", () => {
        state.market = button.dataset.market;
        document.querySelectorAll("[data-market]").forEach((item) => {
          item.setAttribute("aria-selected", item === button ? "true" : "false");
        });
        renderTable();
      });
    });
    document.getElementById("search").addEventListener("input", (event) => {
      state.query = event.target.value;
      renderTable();
    });
    const ark = document.getElementById("ark");
    ark.addEventListener("click", onArkClick);
    ark.addEventListener("input", (event) => {
      if (event.target.id !== "ark-search") return;
      arkState.query = event.target.value;
      paintHoldingReview();
    });
    document.querySelectorAll("[data-sort]").forEach((button) => {
      button.addEventListener("click", () => {
        const key = button.dataset.sort;
        if (state.sortKey === key) {
          state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
        } else {
          state.sortKey = key;
          state.sortDir = key === "symbol" || key === "name" ? "asc" : "desc";
        }
        renderTable();
      });
    });
  }

  function render() {
    const data = state.data;
    document.getElementById("updated").textContent = formatAsOf(data.as_of);
    renderKpis(data);
    renderBanner(data);
    renderArk(data);
    renderCharts(data);
    renderReview(data);
    renderTable();
    ["kpis", "conclusion-banner", "page-nav", "ark", "charts", "review", "holdings"].forEach((id) => {
      document.getElementById(id).hidden = false;
    });
  }

  function renderBanner(data) {
    const review = data.ark_review || {};
    const banner = document.getElementById("conclusion-banner");
    banner.replaceChildren();
    const kicker = document.createElement("p");
    kicker.className = "kicker";
    kicker.textContent = "一句操作結論";
    const line = document.createElement("strong");
    line.textContent = review.one_line || review.conclusion || "這次沒有操作結論。";
    banner.append(kicker, line);
  }

  function renderKpis(data) {
    const weights = data.market_weights_pct || {};
    const host = document.getElementById("kpis");
    host.replaceChildren(
      kpi("整體未實現報酬率", formatPct(data.portfolio_return_pct), signClass(data.portfolio_return_pct), "return"),
      kpi("台股權重", formatWeight(weights.TW), "", "tw"),
      kpi("美股權重", formatWeight(weights.US), "", "us"),
      kpi("總持股檔數", String(data.holding_count ?? data.holdings.length), "", "count")
    );
  }

  function kpi(label, value, className, key) {
    const card = document.createElement("article");
    card.className = "kpi";
    const name = document.createElement("p");
    name.className = "kpi-label";
    name.textContent = label;
    const number = document.createElement("p");
    number.className = "kpi-value" + (className ? " " + className : "");
    number.dataset.kpi = key;
    number.textContent = value;
    card.append(name, number);
    return card;
  }

  function renderCharts(data) {
    renderMix(data);
    renderWeights(data);
    renderContrib(data);
  }

  function renderMix(data) {
    const weights = data.market_weights_pct || {};
    const tw = number(weights.TW) || 0;
    const us = number(weights.US) || 0;
    const total = tw + us || 1;
    const host = document.getElementById("chart-mix");
    host.replaceChildren();
    host.append(heading("台美股權重"));
    const wrap = document.createElement("div");
    wrap.className = "mix";
    wrap.append(donut(tw, us, total));
    const legend = document.createElement("ul");
    legend.className = "legend";
    legend.append(legendItem("台股", tw, "tw"), legendItem("美股", us, "us"));
    wrap.append(legend);
    host.append(wrap);
  }

  function donut(tw, us, total) {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 180 180");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "台股權重 " + formatWeight(tw) + "，美股權重 " + formatWeight(us));
    const radius = 62;
    const circumference = 2 * Math.PI * radius;
    const twShare = tw / total;
    const gap = 0.012;
    const twArc = Math.max(twShare - gap, 0);
    const usArc = Math.max(1 - twShare - gap, 0);
    svg.append(ring(svgNS, radius, circumference, "var(--paper-deep)", 1, 0));
    svg.append(ring(svgNS, radius, circumference, "var(--bun)", twArc, 0));
    svg.append(ring(svgNS, radius, circumference, "var(--us)", usArc, twShare));
    return svg;
  }

  function ring(svgNS, radius, circumference, color, fraction, offset) {
    const circle = document.createElementNS(svgNS, "circle");
    circle.setAttribute("cx", "90");
    circle.setAttribute("cy", "90");
    circle.setAttribute("r", String(radius));
    circle.setAttribute("fill", "none");
    circle.style.stroke = color;
    circle.setAttribute("stroke-width", "18");
    circle.setAttribute("stroke-dasharray", circumference * fraction + " " + circumference);
    circle.setAttribute("stroke-dashoffset", String(-circumference * offset));
    circle.setAttribute("transform", "rotate(-90 90 90)");
    return circle;
  }

  function legendItem(label, value, kind) {
    const item = document.createElement("li");
    const name = document.createElement("span");
    const swatch = document.createElement("span");
    swatch.className = "swatch " + kind;
    name.append(swatch, document.createTextNode(label));
    const metric = document.createElement("strong");
    metric.textContent = formatWeight(value);
    item.append(name, metric);
    return item;
  }

  function renderWeights(data) {
    const host = document.getElementById("chart-weights");
    const rows = [...data.holdings].sort((a, b) => number(b.weight_pct) - number(a.weight_pct)).slice(0, 10);
    const max = Math.max(...rows.map((row) => number(row.weight_pct)), 0.01);
    host.replaceChildren(heading("前 10 大權重"));
    rows.forEach((row) => host.append(barRow(row, max)));
  }

  function barRow(row, max) {
    const line = document.createElement("div");
    line.className = "bar-row";
    const label = document.createElement("span");
    label.className = "bar-label";
    label.textContent = row.symbol || row.name;
    label.title = (row.symbol ? row.symbol + " " : "") + (row.name || "");
    const track = document.createElement("span");
    track.className = "bar-track";
    const fill = document.createElement("span");
    fill.className = "bar-fill " + (row.market === "US" ? "us" : "tw");
    fill.style.width = (number(row.weight_pct) / max) * 100 + "%";
    track.append(fill);
    const value = document.createElement("span");
    value.className = "bar-value";
    value.textContent = formatWeight(row.weight_pct);
    line.append(label, track, value);
    return line;
  }

  function renderContrib(data) {
    const host = document.getElementById("chart-contrib");
    const positive = ranked(data.holdings.filter((row) => number(row.contribution_pct) > 0), "contribution_pct", "desc", 5);
    const negative = ranked(data.holdings.filter((row) => number(row.contribution_pct) < 0), "contribution_pct", "asc", 5);
    const rows = [...positive, ...negative];
    const max = Math.max(...rows.map((row) => Math.abs(number(row.contribution_pct))), 0.01);
    host.replaceChildren(heading("前 5 正／負報酬貢獻"));
    if (!rows.length) {
      host.append(note("目前沒有非零的報酬貢獻。"));
      return;
    }
    rows.forEach((row) => host.append(divergingRow(row, max)));
  }

  function divergingRow(row, max) {
    const value = number(row.contribution_pct);
    const line = document.createElement("div");
    line.className = "div-row";
    const label = document.createElement("span");
    label.className = "div-label";
    label.textContent = row.symbol || row.name;
    label.title = (row.symbol ? row.symbol + " " : "") + (row.name || "");
    const track = document.createElement("span");
    track.className = "div-track";
    const fill = document.createElement("span");
    fill.className = "div-fill " + signClass(value);
    fill.style.width = (Math.abs(value) / max) * 50 + "%";
    track.append(fill);
    const metric = document.createElement("span");
    metric.className = "div-value " + signClass(value);
    metric.textContent = formatPct(value);
    line.append(label, track, metric);
    return line;
  }

  function renderReview(data) {
    const review = data.review || {};
    const changes = review.changes || {};
    const host = document.getElementById("review-grid");
    host.replaceChildren(
      metricCard("最強個股", review.top_gainers || [], "unrealized_return_pct", formatPct),
      metricCard("最弱個股", review.top_losers || [], "unrealized_return_pct", formatPct),
      metricCard("主要正貢獻", review.top_positive_contributors || [], "contribution_pct", formatPct),
      metricCard("主要負貢獻", review.top_negative_contributors || [], "contribution_pct", formatPct),
      metricCard("K9 低檔觀察", review.k9_oversold || [], "k9", formatK9),
      metricCard("K9 高檔觀察", review.k9_overbought || [], "k9", formatK9),
      changesCard(review, changes)
    );
  }

  function metricCard(title, rows, field, formatter) {
    const card = document.createElement("article");
    card.className = "card review-card";
    card.append(heading(title, "h3"));
    if (!rows.length) {
      card.append(note("無"));
      return card;
    }
    const list = document.createElement("ol");
    rows.forEach((item) => {
      const li = document.createElement("li");
      const symbol = document.createElement("span");
      symbol.className = "sym";
      symbol.textContent = item.symbol || "—";
      const name = document.createElement("span");
      name.className = "nm";
      name.textContent = item.name || "";
      const metric = document.createElement("span");
      const value = number(item[field]);
      metric.className = "metric " + (field === "k9" ? k9Class(value) : signClass(value));
      metric.textContent = formatter(value);
      li.append(symbol, name, metric);
      list.append(li);
    });
    card.append(list);
    return card;
  }

  function changesCard(review, changes) {
    const card = document.createElement("article");
    card.className = "card review-card span-2";
    card.append(heading("持股變動", "h3"));
    const added = changes.added || [];
    const removed = changes.removed || [];
    const shifts = changes.weight_shifts || [];
    if (!review.has_previous) {
      card.append(note("尚無前期快照可比較。"));
      return card;
    }
    if (!added.length && !removed.length && !shifts.length) {
      card.append(note("與前次快照相比，沒有新增、移除，也沒有達 0.30 個百分點的權重變動。"));
      return card;
    }
    if (added.length) card.append(changeBlock("新增", added, (item) => "權重 " + formatWeight(item.weight_pct)));
    if (removed.length) card.append(changeBlock("移除", removed, (item) => "前期權重 " + formatWeight(item.weight_pct)));
    if (shifts.length) {
      card.append(
        changeBlock("權重變動", shifts, (item) => {
          const delta = number(item.delta_weight_pct);
          const sign = delta > 0 ? "+" : "";
          return formatWeight(item.from_weight_pct) + " → " + formatWeight(item.to_weight_pct) + "（" + sign + delta.toFixed(2) + "）";
        })
      );
    }
    return card;
  }

  function changeBlock(title, rows, detail) {
    const block = document.createElement("div");
    block.className = "change-block";
    const headingNode = document.createElement("h4");
    headingNode.textContent = title;
    block.append(headingNode);
    rows.forEach((item) => {
      const line = document.createElement("p");
      line.className = "change-line";
      const name = document.createElement("span");
      name.textContent = [item.symbol, item.name].filter(Boolean).join(" ");
      const value = document.createElement("span");
      value.className = "num";
      value.textContent = detail(item);
      line.append(name, value);
      block.append(line);
    });
    return block;
  }

  function renderTable() {
    const data = state.data;
    const counts = { ALL: data.holdings.length, TW: 0, US: 0 };
    data.holdings.forEach((row) => {
      if (counts[row.market] != null) counts[row.market] += 1;
    });
    document.querySelector('[data-market="ALL"]').textContent = "全部 " + counts.ALL;
    document.querySelector('[data-market="TW"]').textContent = "台股 " + counts.TW;
    document.querySelector('[data-market="US"]').textContent = "美股 " + counts.US;

    const query = state.query.trim().toLowerCase();
    let rows = data.holdings.filter((row) => state.market === "ALL" || row.market === state.market);
    if (query) {
      rows = rows.filter((row) => {
        return (row.symbol || "").toLowerCase().includes(query) || (row.name || "").toLowerCase().includes(query);
      });
    }
    rows.sort((a, b) => compareRows(a, b, state.sortKey, state.sortDir));

    document.querySelectorAll("[data-sort]").forEach((button) => {
      const cell = button.closest("th");
      if (button.dataset.sort === state.sortKey) {
        cell.setAttribute("aria-sort", state.sortDir === "asc" ? "ascending" : "descending");
      } else {
        cell.setAttribute("aria-sort", "none");
      }
    });

    const body = document.getElementById("rows");
    body.replaceChildren();
    rows.forEach((row) => body.append(tableRow(row)));
    document.getElementById("holding-count-label").textContent = "顯示 " + rows.length + " / " + data.holdings.length;
    document.getElementById("table-empty").hidden = rows.length !== 0;
  }

  function tableRow(row) {
    const tr = document.createElement("tr");
    tr.dataset.symbol = row.symbol || "";
    tr.dataset.market = row.market || "";
    const market = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = "badge " + (row.market === "US" ? "badge-us" : "badge-tw");
    badge.textContent = row.market === "US" ? "美股" : "台股";
    market.append(badge);
    tr.append(market, textCell(row.symbol || "—"), textCell(row.name || "—"));
    tr.append(numberCell(formatWeight(row.weight_pct), ""));
    tr.append(numberCell(formatPct(row.unrealized_return_pct), signClass(row.unrealized_return_pct)));
    tr.append(numberCell(formatPct(row.contribution_pct), signClass(row.contribution_pct)));
    const k9 = number(row.k9);
    tr.append(numberCell(formatK9(k9), k9Class(k9)));
    return tr;
  }

  function textCell(value) {
    const cell = document.createElement("td");
    cell.textContent = value;
    return cell;
  }

  function numberCell(value, className) {
    const cell = document.createElement("td");
    cell.className = "num" + (className ? " " + className : "");
    cell.textContent = value;
    return cell;
  }

  function compareRows(a, b, key, dir) {
    const left = sortValue(a, key);
    const right = sortValue(b, key);
    if (left == null && right == null) return 0;
    if (left == null) return 1;
    if (right == null) return -1;
    let diff = 0;
    if (typeof left === "number" && typeof right === "number") diff = left - right;
    else diff = String(left).localeCompare(String(right), "zh-Hant");
    return dir === "asc" ? diff : -diff;
  }

  function sortValue(row, key) {
    if (key === "symbol" || key === "name") return row[key] || "";
    return number(row[key]);
  }

  function ranked(rows, key, dir, limit) {
    return [...rows]
      .sort((a, b) => {
        const diff = number(a[key]) - number(b[key]);
        if (diff !== 0) return dir === "asc" ? diff : -diff;
        return String(a.symbol || "").localeCompare(String(b.symbol || ""));
      })
      .slice(0, limit);
  }

  function heading(text, tag) {
    const node = document.createElement(tag || "h3");
    node.textContent = text;
    return node;
  }

  function note(text) {
    const node = document.createElement("p");
    node.className = "muted";
    node.textContent = text;
    return node;
  }

  function number(value) {
    if (value == null || value === "") return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function signClass(value) {
    const parsed = number(value);
    if (parsed == null || parsed === 0) return "flat";
    return parsed > 0 ? "up" : "down";
  }

  function k9Class(value) {
    const parsed = number(value);
    if (parsed == null) return "flat";
    if (parsed < 20) return "k9-low";
    if (parsed > 80) return "k9-high";
    return "flat";
  }

  function formatPct(value) {
    const parsed = number(value);
    if (parsed == null) return "—";
    let places = Math.abs(parsed) > 0 && Math.abs(parsed) < 0.005 ? 4 : 2;
    let text = parsed.toFixed(places);
    if (Number(text) === 0 && parsed !== 0) text = parsed.toFixed(6);
    if (Number(text) === 0) return "0.00%";
    return (parsed > 0 ? "+" : "") + text + "%";
  }

  function formatWeight(value) {
    const parsed = number(value);
    if (parsed == null) return "—";
    return parsed.toFixed(2) + "%";
  }

  function formatK9(value) {
    const parsed = number(value);
    if (parsed == null) return "—";
    return parsed.toFixed(1);
  }

  const arkState = { market: "ALL", status: "ALL", query: "", open: new Set() };

  function onArkClick(event) {
    const market = event.target.closest("[data-ark-market]");
    if (market) {
      arkState.market = market.dataset.arkMarket;
      paintHoldingReview();
      return;
    }
    const status = event.target.closest("[data-ark-status]");
    if (status) {
      arkState.status = status.dataset.arkStatus;
      paintHoldingReview();
      return;
    }
    const toggle = event.target.closest("[data-expand]");
    if (!toggle) return;
    const symbol = toggle.dataset.expand;
    if (arkState.open.has(symbol)) arkState.open.delete(symbol);
    else arkState.open.add(symbol);
    paintHoldingReview();
  }

  function renderArk(data) {
    const review = data.ark_review;
    const nav = document.getElementById("section-nav");
    const host = document.getElementById("ark-sections");
    nav.replaceChildren();
    host.replaceChildren();
    if (!review) {
      host.append(note("這次還沒有方舟複盤。"));
      return;
    }
    (review.sections || []).forEach((section, index) => {
      const link = document.createElement("a");
      link.href = "#sec-" + section.id;
      link.textContent = index + 1 + " " + section.title;
      nav.append(link);
    });
    host.append(
      sectionBlock("summary", "1. 先講總結", (box) => {
        paragraphs(box, review.summary && review.summary.paragraphs);
        const take = document.createElement("p");
        take.className = "ark-copy";
        const label = document.createElement("strong");
        label.textContent = "這次最重要的一句：";
        take.append(label, document.createTextNode(review.summary.takeaway || review.one_line || ""));
        box.append(take);
      }),
      sectionBlock("inventory", "2. 庫存總覽", (box) => {
        paragraphs(box, review.inventory.paragraphs);
        box.append(pairList("正貢獻前 5", review.inventory.top_positive, "contribution_pct"));
        box.append(pairList("負貢獻前 5", review.inventory.top_negative, "contribution_pct"));
      }),
      sectionBlock("structure", "3. 部位結構", (box) => {
        const tag = document.createElement("p");
        tag.className = "verdict";
        tag.textContent = "結構判定：" + (review.structure.verdict_tag || "—");
        box.append(tag);
        paragraphs(box, review.structure.paragraphs);
        const themes = document.createElement("ul");
        themes.className = "legend";
        (review.structure.themes || []).forEach((theme) => {
          const item = document.createElement("li");
          const name = document.createElement("span");
          name.textContent = theme.label + " · " + theme.count + " 檔";
          const weight = document.createElement("strong");
          weight.textContent = formatWeight(theme.weight_pct);
          item.append(name, weight);
          themes.append(item);
        });
        box.append(themes);
      }),
      sectionBlock("holdings", "4. 各檔檢視", (box) => {
        box.append(arkTools());
        const wrap = document.createElement("div");
        wrap.className = "table-scroll";
        wrap.append(reviewTable());
        box.append(wrap);
        const empty = document.createElement("p");
        empty.id = "ark-empty";
        empty.className = "empty";
        empty.hidden = true;
        empty.textContent = "沒有符合的持股。";
        box.append(empty);
      }),
      sectionBlock("ranks", "5. 方舟位階排序", (box) => {
        paragraphs(box, review.ranks.paragraphs);
        box.append(rankCard("報酬不如預期，需運用調節四問", review.ranks.adjust_four));
        box.append(rankCard("高位階，留意調節", review.ranks.high_level));
        box.append(rankCard("題材雖強但位階不具優勢", review.ranks.theme_no_edge));
      }),
      sectionBlock("four_questions", "6. 調節四問", (box) => {
        const list = document.createElement("div");
        list.className = "qa";
        (review.four_questions || []).forEach((item) => list.append(questionCard(item)));
        if (!(review.four_questions || []).length) list.append(note("這次沒有需要優先四問的部位。"));
        box.append(list);
      }),
      sectionBlock("risk", "7. 風控水位", (box) => {
        const level = document.createElement("p");
        level.className = "verdict";
        level.textContent = "風險水位：" + (review.risk.level || "—");
        box.append(level);
        paragraphs(box, review.risk.paragraphs);
      }),
      sectionBlock("macro", "8. 搭配時事／總經／大盤", (box) => {
        const impact = document.createElement("p");
        impact.className = "ark-copy";
        impact.textContent = review.macro.operation_impact || "";
        box.append(impact);
        const cards = document.createElement("div");
        cards.className = "macro-list";
        (review.macro.signals || []).forEach((signal) => cards.append(macroCard(signal)));
        box.append(cards);
        if ((review.macro.notes || []).length) {
          const notes = document.createElement("ul");
          review.macro.notes.forEach((item) => {
            const li = document.createElement("li");
            li.textContent = item;
            notes.append(li);
          });
          box.append(notes);
        }
      }),
      sectionBlock("final", "9. 最後總結評估", (box) => {
        const grid = document.createElement("div");
        grid.className = "split";
        grid.append(bulletCard("優勢", review.final.strengths));
        grid.append(bulletCard("風險", review.final.risks));
        grid.append(bulletCard("接下來最值得觀察", review.final.watch));
        box.append(grid);
      }),
      sectionBlock("conclusion", "10. 一句操作結論", (box) => {
        const line = document.createElement("p");
        line.className = "ark-copy";
        const strong = document.createElement("strong");
        strong.textContent = review.conclusion || review.one_line || "";
        line.append(strong);
        box.append(line);
      })
    );
    paintHoldingReview();
  }

  function sectionBlock(id, title, fill) {
    const section = document.createElement("article");
    section.className = "card ark-section";
    section.id = "sec-" + id;
    section.append(heading(title));
    fill(section);
    return section;
  }

  function paragraphs(box, rows) {
    (rows || []).forEach((item) => {
      const p = document.createElement("p");
      p.className = "ark-copy";
      p.textContent = item;
      box.append(p);
    });
  }

  function pairList(title, rows, field) {
    const card = document.createElement("div");
    card.className = "rank-card";
    card.append(heading(title, "h4"));
    const list = document.createElement("ol");
    list.className = "review-card";
    (rows || []).forEach((item) => {
      const li = document.createElement("li");
      const symbol = document.createElement("span");
      symbol.className = "sym";
      symbol.textContent = item.symbol || "—";
      const name = document.createElement("span");
      name.className = "nm";
      name.textContent = item.name || "";
      const metric = document.createElement("span");
      metric.className = "metric " + signClass(item[field]);
      metric.textContent = formatPct(item[field]);
      li.append(symbol, name, metric);
      list.append(li);
    });
    if (!(rows || []).length) card.append(note("無"));
    else card.append(list);
    return card;
  }

  function arkTools() {
    const bar = document.createElement("div");
    bar.className = "ark-tools";
    [["ALL", "全部"], ["TW", "台股"], ["US", "美股"]].forEach(([id, label]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.arkMarket = id;
      button.textContent = label;
      button.setAttribute("aria-selected", arkState.market === id ? "true" : "false");
      bar.append(button);
    });
    [["ALL", "全部狀態"], ["邏輯仍在", "邏輯仍在"], ["邏輯轉弱", "邏輯轉弱"], ["需重新確認", "需重新確認"]].forEach(([id, label]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.arkStatus = id;
      button.textContent = label;
      button.setAttribute("aria-selected", arkState.status === id ? "true" : "false");
      bar.append(button);
    });
    const label = document.createElement("label");
    label.className = "search";
    const span = document.createElement("span");
    span.textContent = "搜尋";
    const input = document.createElement("input");
    input.id = "ark-search";
    input.type = "search";
    input.placeholder = "代號或名稱";
    input.value = arkState.query;
    label.append(span, input);
    bar.append(label);
    return bar;
  }

  function reviewTable() {
    const table = document.createElement("table");
    table.className = "review-table";
    table.innerHTML = "<caption class='sr-only'>各檔位階、部位與邏輯</caption><thead><tr><th>市場</th><th>代號</th><th>名稱</th><th>權重</th><th>報酬率</th><th>K9</th><th>位階</th><th>部位</th><th>邏輯</th></tr></thead>";
    const body = document.createElement("tbody");
    body.id = "ark-rows";
    table.append(body);
    return table;
  }

  function paintHoldingReview() {
    const review = state.data && state.data.ark_review;
    const body = document.getElementById("ark-rows");
    if (!review || !body) return;
    document.querySelectorAll("[data-ark-market]").forEach((button) => {
      button.setAttribute("aria-selected", button.dataset.arkMarket === arkState.market ? "true" : "false");
    });
    document.querySelectorAll("[data-ark-status]").forEach((button) => {
      button.setAttribute("aria-selected", button.dataset.arkStatus === arkState.status ? "true" : "false");
    });
    const query = arkState.query.trim().toLowerCase();
    const rows = (review.holdings_review || []).filter((row) => {
      if (arkState.market !== "ALL" && row.market !== arkState.market) return false;
      if (arkState.status !== "ALL" && row.logic_status !== arkState.status) return false;
      if (!query) return true;
      return (row.symbol || "").toLowerCase().includes(query) || (row.name || "").toLowerCase().includes(query);
    });
    body.replaceChildren();
    rows.forEach((row) => {
      const tr = document.createElement("tr");
      const market = document.createElement("td");
      market.textContent = row.market === "US" ? "美股" : "台股";
      const symbol = document.createElement("td");
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.expand = row.symbol;
      button.textContent = row.symbol || "—";
      symbol.append(button);
      const name = document.createElement("td");
      name.textContent = row.name || "";
      tr.append(market, symbol, name);
      tr.append(numberCell(formatWeight(row.weight_pct), ""));
      tr.append(numberCell(formatPct(row.unrealized_return_pct), signClass(row.unrealized_return_pct)));
      tr.append(numberCell(formatK9(row.k9), k9Class(row.k9)));
      const level = document.createElement("td");
      level.textContent = row.level_band || "—";
      const size = document.createElement("td");
      size.textContent = row.size_tier || "—";
      const logic = document.createElement("td");
      logic.textContent = row.logic_status || "—";
      logic.className = row.logic_status === "邏輯轉弱" ? "logic-weak" : row.logic_status === "邏輯仍在" ? "logic-ok" : "";
      tr.append(level, size, logic);
      body.append(tr);
      if (arkState.open.has(row.symbol)) {
        const detail = document.createElement("tr");
        detail.className = "detail-row";
        const cell = document.createElement("td");
        cell.colSpan = 9;
        [row.level_note, row.size_note, row.logic_note].forEach((item) => {
          const p = document.createElement("p");
          p.className = "ark-copy";
          p.textContent = item || "";
          cell.append(p);
        });
        detail.append(cell);
        body.append(detail);
      }
    });
    const empty = document.getElementById("ark-empty");
    if (empty) empty.hidden = rows.length !== 0;
  }

  function rankCard(title, rows) {
    const card = document.createElement("div");
    card.className = "rank-card";
    card.append(heading(title, "h4"));
    if (!(rows || []).length) {
      card.append(note("無"));
      return card;
    }
    const list = document.createElement("ol");
    rows.forEach((item) => {
      const li = document.createElement("li");
      const name = document.createElement("strong");
      name.textContent = (item.symbol || "—") + " " + (item.name || "");
      const reason = document.createElement("p");
      reason.className = "ark-copy";
      reason.textContent = item.reason || "";
      li.append(name, reason);
      list.append(li);
    });
    card.append(list);
    return card;
  }

  function questionCard(item) {
    const card = document.createElement("details");
    card.className = "qa-card";
    const summary = document.createElement("summary");
    const title = document.createElement("h4");
    title.textContent = (item.symbol || "—") + " " + (item.name || "");
    const action = document.createElement("span");
    action.className = "action" + (item.action === "優先檢討減碼" ? " cut" : "");
    action.textContent = item.action || "";
    const meta = document.createElement("span");
    meta.className = "mini-metrics";
    meta.textContent = "權重 " + formatWeight(item.weight_pct) + "　報酬 " + formatPct(item.unrealized_return_pct) + "　貢獻 " + formatPct(item.contribution_pct);
    summary.append(title, action, meta);
    card.append(summary);
    [["邏輯是否還在？", item.logic], ["資金效率高不高？", item.efficiency], ["是否有更適合的配置？", item.alternative], ["續抱的風險與機會是否合理？", item.risk_reward]].forEach(([label, answer]) => {
      const p = document.createElement("p");
      p.className = "ark-copy";
      const strong = document.createElement("strong");
      strong.textContent = label;
      p.append(strong, document.createTextNode(answer || ""));
      card.append(p);
    });
    return card;
  }

  function macroCard(signal) {
    const card = document.createElement("article");
    card.className = "macro-card";
    const title = document.createElement("h4");
    title.textContent = signal.name || signal.symbol || "";
    const score = document.createElement("span");
    score.className = "score " + (signal.score === "加分" ? "plus" : signal.score === "扣分" ? "minus" : "");
    score.textContent = signal.score || "中性";
    title.append(" ");
    title.append(score);
    card.append(title);
    const metrics = document.createElement("p");
    metrics.className = "mini-metrics";
    if (!signal.available) {
      metrics.textContent = "公開行情暫缺";
    } else {
      const bits = [
        "水準 " + formatIndex(signal),
        "1日 " + formatPct(signal.change_1d_pct),
        "5日 " + formatPct(signal.change_5d_pct),
        maText(signal.above_ma20, 20),
        maText(signal.above_ma60, 60),
      ];
      if (signal.cached) bits.push("沿用上次");
      metrics.textContent = bits.join("　");
    }
    const noteText = document.createElement("p");
    noteText.className = "ark-copy";
    noteText.textContent = signal.note || "";
    card.append(metrics, noteText);
    return card;
  }

  function formatIndex(signal) {
    const value = number(signal.index_level);
    if (value == null) return "—";
    if (signal.id === "tnx") return value.toFixed(2) + "%";
    if (signal.id === "vix" || signal.id === "usdtwd") return value.toFixed(2);
    return new Intl.NumberFormat("zh-Hant", { maximumFractionDigits: 0 }).format(value) + " 點";
  }

  function maText(flag, days) {
    if (flag == null) return days + "日線不足";
    return days + "日線" + (flag ? "之上" : "之下");
  }

  function bulletCard(title, rows) {
    const card = document.createElement("div");
    card.className = "rank-card";
    card.append(heading(title, "h4"));
    const list = document.createElement("ul");
    (rows || []).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      list.append(li);
    });
    if (!(rows || []).length) card.append(note("無"));
    else card.append(list);
    return card;
  }

  function formatAsOf(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || "");
    if (!match) return "更新時間未知";
    return match[1] + "-" + match[2] + "-" + match[3] + " " + match[4] + ":" + match[5] + "（台北時間）";
  }
})();
