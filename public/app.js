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
    renderCharts(data);
    renderReview(data);
    renderTable();
    ["kpis", "charts", "review", "holdings"].forEach((id) => {
      document.getElementById(id).hidden = false;
    });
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

  function formatAsOf(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || "");
    if (!match) return "更新時間未知";
    return match[1] + "-" + match[2] + "-" + match[3] + " " + match[4] + ":" + match[5] + "（台北時間）";
  }
})();
