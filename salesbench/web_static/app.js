const element = id => document.getElementById(id);
let selected = null;
let poll = null;
const numbers = new Intl.NumberFormat("ru", { maximumFractionDigits: 6 });
const statuses = {
  running: "Обрабатывается", stopping: "Ожидает завершения текущего вызова",
  answered: "Готово", clarify: "Нужно уточнение", unsupported: "Недостаточно данных",
  incomplete: "Запрос не завершён", canceled: "Остановлен"
};
const reasons = {
  error: "ошибка обработки", deadline: "истёк лимит времени", call_limit: "лимит вызовов",
  repair_limit: "лимит исправлений", sql_attempt_limit: "лимит попыток SQL",
  usage_unknown: "провайдер не сообщил расход"
};

function tag(name, text) {
  const node = document.createElement(name);
  node.textContent = text;
  return node;
}

async function api(url, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "content-type": "application/json", "X-Salesbench": "1" },
    body: JSON.stringify(body)
  };
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

async function history() {
  const items = await api("/api/jobs");
  element("history").replaceChildren(...items.map(item => {
    const row = tag("li", "");
    const button = tag("button", item.question + " · " + statuses[item.state]);
    button.type = "button";
    button.addEventListener("click", () => select(item.id));
    row.append(button);
    return row;
  }));
}

const chartNumbers = new Intl.NumberFormat("ru", { maximumSignificantDigits: 17 });
const axisNumbers = new Intl.NumberFormat("ru", { notation: "compact", maximumSignificantDigits: 3 });
let chartObserver;

function svgNode(name, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function drawBars(rows, container) {
  const min = Math.min(0, ...rows.map(row => row.value));
  const max = Math.max(0, ...rows.map(row => row.value));
  const percent = value => 100 * ((value - min) / (max - min || 1));
  const zero = percent(0);
  const list = tag("ul", "");
  list.className = "bar-list";
  for (const row of rows) {
    const item = tag("li", "");
    const label = tag("span", row.label);
    const value = tag("strong", chartNumbers.format(row.value));
    const track = svgNode("svg", { width: "100%", height: 9, "aria-hidden": true });
    const end = percent(row.value);
    track.append(svgNode("rect", {
      x: Math.min(zero, end) + "%", y: 1, width: Math.abs(end - zero) + "%", height: 7,
      rx: 3, class: row.value < 0 ? "negative-bar" : "positive-bar"
    }), svgNode("line", { x1: zero + "%", x2: zero + "%", y1: 0, y2: 9, class: "baseline" }));
    item.append(label, value, track);
    list.append(item);
  }
  container.append(list);
}

function drawTrend(input, container) {
  const rows = [...input].sort((a, b) => a.label.localeCompare(b.label, "ru", { numeric: true }));
  const monthly = rows.every(row => /^\d{4}-(0[1-9]|1[0-2])$/.test(row.label));
  const periods = rows.map((row, i) => monthly
    ? Number(row.label.slice(0, 4)) * 12 + Number(row.label.slice(5)) : i);
  const low = Math.min(0, ...rows.map(row => row.value));
  const high = Math.max(0, ...rows.map(row => row.value)) || (low === 0 ? 1 : 0);
  const slider = tag("input", "");
  slider.type = "range";
  slider.min = 0;
  slider.max = rows.length - 1;
  slider.value = slider.max;
  slider.setAttribute("aria-label", "Период на графике");
  const readout = tag("div", "");
  readout.className = "period-value";
  const plot = svgNode("svg", { class: "trend", role: "img", "aria-label": "Динамика значений по периодам" });
  container.append(readout, plot, slider);
  let positions = [];
  let marker, guide;

  function selectPeriod() {
    const index = Number(slider.value);
    const row = rows[index];
    readout.replaceChildren(tag("span", row.label), tag("strong", chartNumbers.format(row.value)));
    slider.setAttribute("aria-valuetext", row.label + ", " + chartNumbers.format(row.value));
    const [x, y] = positions[index];
    marker.setAttribute("cx", x);
    marker.setAttribute("cy", y);
    guide.setAttribute("x1", x);
    guide.setAttribute("x2", x);
  }

  function paint() {
    const width = Math.floor(plot.getBoundingClientRect().width);
    if (!width) return;
    const left = 60, right = width - 12, top = 14, bottom = 164;
    plot.setAttribute("viewBox", [0, 0, width, 204].join(" "));
    plot.replaceChildren();
    function caption(x, y, value, anchor) {
      const label = svgNode("text", { x, y, "text-anchor": anchor });
      label.textContent = value;
      plot.append(label);
    }
    const y = value => bottom - (value - low) / (high - low) * (bottom - top);
    for (let i = 0; i <= 4; i++) {
      const value = low + (high - low) * (i / 4);
      plot.append(svgNode("line", { x1: left, x2: right, y1: y(value), y2: y(value), class: "grid" }));
      caption(left - 8, y(value) + 4, axisNumbers.format(value), "end");
    }
    const span = periods.at(-1) - periods[0];
    positions = rows.map((row, i) => [
      left + (span ? (periods[i] - periods[0]) / span : i / (rows.length - 1)) * (right - left),
      y(row.value)
    ]);
    const path = positions.map(([x, py], i) => {
      const start = i === 0 || (monthly && periods[i] - periods[i - 1] > 1);
      return (start ? "M" : "L") + x + " " + py;
    }).join(" ");
    plot.append(svgNode("path", { d: path, class: "trend-line" }));
    if (rows.length <= 48 || monthly) {
      for (const [cx, cy] of positions) plot.append(svgNode("circle", { cx, cy, r: 2.5, class: "point" }));
    }
    caption(left, bottom + 27, rows[0].label, "start");
    caption(right, bottom + 27, rows.at(-1).label, "end");
    guide = svgNode("line", { y1: top, y2: bottom, class: "guide" });
    marker = svgNode("circle", { r: 5, class: "selected-point" });
    plot.append(guide, marker);
    selectPeriod();
  }
  plot.addEventListener("pointermove", event => {
    if (!positions.length) return;
    const x = event.clientX - plot.getBoundingClientRect().left;
    slider.value = positions.reduce((best, point, i) =>
      Math.abs(point[0] - x) < Math.abs(positions[best][0] - x) ? i : best, 0);
    selectPeriod();
  });
  slider.addEventListener("input", selectPeriod);
  paint();
  chartObserver = new ResizeObserver(paint);
  chartObserver.observe(container);
}

function drawChart(rows, type, job, prefix = "") {
  const container = element(prefix + "chart");
  container.replaceChildren();
  if (!prefix) element("row-count").textContent = "(" + rows.length + ")";
  element(prefix + "chart-source").textContent = (job.dataset === "olist" ? "Olist" : "Учебные продажи") + " · PostgreSQL";
  if (rows.length === 1) {
    element(prefix + "chart-title").textContent = rows[0].label;
    const value = tag("strong", chartNumbers.format(rows[0].value));
    value.className = "single-value";
    container.append(value);
  } else if (type === "line") {
    element(prefix + "chart-title").textContent = "Динамика по периодам";
    drawTrend(rows, container);
  } else {
    element(prefix + "chart-title").textContent = "Сравнение групп";
    drawBars(rows, container);
  }
}

function render(job, id) {
  chartObserver?.disconnect();
  element("cancel").hidden = job.state !== "running";
  element("status").textContent = (job.demo ? "Демо · " : "") + statuses[job.state];
  const result = job.result;
  element("result").hidden = !result;
  if (!result) return;
  const rows = result.rows || [];
  element("answer-heading").textContent = job.question;
  element("download").href = "/api/jobs/" + id + "/download";
  element("answer").textContent = result.report?.summary || result.message || reasons[result.reason] || result.reason || "";
  element("sql-section").hidden = !result.sql;
  element("sql").textContent = result.sql;
  element("output").hidden = rows.length === 0;
  element("rows").replaceChildren(...rows.map(row => {
    const tr = tag("tr", "");
    tr.append(tag("td", row.label), tag("td", chartNumbers.format(row.value)));
    return tr;
  }));
  if (rows.length) drawChart(rows, result.report.chart, job);
  element("steps").replaceChildren(...(result.steps || []).map(step => {
    const operation = { plan: "План", sql: "SQL", mcp: "Каталог", error: "Ошибка", verification: "Проверка", arbitration: "Выбор кандидата" };
    const detail = step.message ?? step.reason ?? step.instruction ?? step.error ?? (step.rows == null ? "" : "строк " + step.rows);
    return tag("li", [operation[step.kind], step.role || step.tool, detail].filter(Boolean).join(" · "));
  }));
  const shown = [
    ["Время, с", "seconds"], ["Токены входа", "input_tokens"], ["Токены выхода", "output_tokens"],
    ["Известные токены входа", "known_input_tokens"], ["Известные токены выхода", "known_output_tokens"],
    ["Вызовы модели", "calls"], ["SQL", "sql_calls"], ["MCP", "mcp_calls"],
    ["Стоимость, " + (result.metrics?.currency || "USD"), "cost"],
    ["Известная стоимость, " + (result.metrics?.currency || "USD"), "known_cost"]
  ];
  element("metrics").replaceChildren(...shown.flatMap(([label, key]) => {
    const value = result.metrics?.[key];
    return [tag("dt", label), tag("dd", value == null ? "неизвестно" : numbers.format(value))];
  }));
}

async function select(id) {
  selected = id;
  clearTimeout(poll);
  try {
    const job = await api("/api/jobs/" + id);
    if (selected !== id) return;
    render(job, id);
    if (!job.result) poll = setTimeout(() => select(id), 800);
    else await history();
  } catch (error) {
    element("status").textContent = error.message;
  }
}

function initAnalysis() {
  element("mode").addEventListener("change", () => {
    element("demo-examples").hidden = element("mode").value !== "demo";
  });

  element("demo-examples").addEventListener("click", event => {
    const button = event.target.closest("[data-question]");
    if (button) {
      element("question").value = button.dataset.question;
      element("question").focus();
    }
  });

  element("form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const result = await api("/api/jobs", {
        question: element("question").value, variant: element("variant").value,
        dataset: element("dataset").value, demo: element("mode").value === "demo"
      });
      void select(result.id);
      await history();
    } catch (error) {
      element("status").textContent = error.message;
    }
  });

  element("cancel").addEventListener("click", async () => {
    if (selected === null) return;
    const id = selected;
    try {
      await api("/api/jobs/" + id + "/cancel", {});
      if (id === selected) void select(id);
    } catch (error) {
      element("status").textContent = error.message;
    }
  });

  history().catch(error => { element("status").textContent = error.message; });
}

const architectures = {pipeline: "Pipeline", agent: "Agent", mas1: "MAS-1", mas2: "MAS-2"};

function resultTable(rows) {
  if (!rows?.length) return tag("p", "Строк нет.");
  const table = tag("table", "");
  const head = table.createTHead().insertRow();
  head.append(tag("th", "Группа"), tag("th", "Значение"));
  const body = table.createTBody();
  for (const row of rows) {
    body.insertRow().append(tag("td", row.label), tag("td", chartNumbers.format(row.value)));
  }
  return table;
}

function section(title, ...children) {
  const block = tag("details", "");
  block.append(tag("summary", title), ...children);
  return block;
}

function showRecord(record) {
  chartObserver?.disconnect();
  const {result: r, assessment: score} = record;
  const rows = r.rows || [];
  const metrics = r.metrics;
  element("pilot-run").hidden = false;
  element("pilot-heading").textContent = architectures[record.configuration] + " · " + (statuses[r.status] || r.status);
  element("pilot-summary").textContent = r.report?.summary || r.message || reasons[r.reason] || r.reason;
  element("pilot-figure").hidden = !rows.length;
  if (rows.length) drawChart(rows, r.report.chart, r, "pilot-");
  const content = element("pilot-details");
  content.replaceChildren();
  if (score.correct_undelivered) content.append(tag("p", "Промежуточная таблица совпала с эталоном. Пользователь её не получил."));
  if (score.first_candidate_success === false && score.table_correct && r.status === "answered") {
    content.append(tag("p", "Первый кандидат не дал верной таблицы. В итоговом ответе таблица совпала с эталоном."));
  }
  if (score.table_correct != null) {
    const verdict = value => value ? "верно" : "ошибка";
    content.append(tag("p", "Автооценка · таблица: " + verdict(score.table_correct) +
      " · график: " + verdict(score.chart_correct) + " · формат: " + verdict(score.format_correct)));
    if (record.reference_rows) content.append(section("Эталонная таблица", resultTable(record.reference_rows)));
  } else {
    content.append(tag("p", "Автооценка объяснения · " + (score.disposition_correct ? "зачтено" : "не зачтено") +
      ". Окончательный разбор формулировки выполняется по ручной рубрике."));
  }
  const first = r.steps.find(step => step.first_candidate);
  if (score.first_candidate_success !== null) {
    content.append(section("Первый SQL и результат",
      tag("pre", first?.sql || "Текст первого SQL не записан."), resultTable(r.first_rows)));
  }
  for (const step of r.steps) {
    if (step.kind === "sql") {
      const title = [step.role, step.round && "раунд " + step.round, step.error || "SQL"].filter(Boolean).join(" · ");
      const detail = section(title, tag("pre", step.sql || "Текст SQL не записан."));
      if (step.result_rows) detail.append(resultTable(step.result_rows));
      if (step.reason) detail.append(tag("p", step.reason));
      content.append(detail);
    } else if (step.kind === "verification" || step.kind === "arbitration") {
      const decision = step.kind === "verification" ? (step.accepted ? "принято" : "на исправление")
        : step.selected_role || (step.index != null ? "кандидат " + (step.index + 1) : "на исправление");
      content.append(tag("p", [step.role, decision, step.target, step.reason].filter(Boolean).join(" · ")));
    } else if (step.kind === "error" || step.kind === "plan") {
      content.append(section(step.role + (step.kind === "plan" ? " · план" : " · ошибка"),
        tag("p", step.instruction || step.message || "")));
    }
  }
  if (rows.length) content.append(section("Итоговый SQL и таблица", tag("pre", r.sql), resultTable(rows)));
  const count = key => metrics[key] == null ? "неизвестно" : numbers.format(metrics[key]);
  content.append(tag("p", "Вызовы модели · " + count("calls") + "　SQL · " + count("sql_calls") +
    "　MCP · " + count("mcp_calls") + "　Токены вход / выход · " + count("input_tokens") + " / " + count("output_tokens")));
}

function pilotCost(metrics) {
  const unit = " " + metrics.currency;
  if (metrics.cost != null) return chartNumbers.format(metrics.cost) + unit;
  return metrics.known_cost == null ? "неизвестно" : "неизвестно (≥ " + chartNumbers.format(metrics.known_cost) + unit + ")";
}

function showPilot(plan, records) {
  if (plan.phase !== "pilot" || !plan.model || !Number.isInteger(plan.runs) || plan.runs < 1) {
    throw Error("Выберите план пилота Olist.");
  }
  const groups = new Map(), seen = new Set();
  for (const record of records) {
    const r = record.result;
    if (!r || r.demo || r.model === "demo-scripted-v1" || r.dataset !== "olist" ||
        r.model !== plan.model || !Object.hasOwn(architectures, record.configuration) ||
        r.variant !== record.configuration || !Number.isInteger(record.repeat) || record.repeat < 1 ||
        record.repeat > plan.repeats || !/^D0[1-4]$/.test(record.task) ||
        (plan.campaign_id && plan.campaign_id !== record.campaign_id) ||
        typeof record.assessment?.final_success !== "boolean" || !Array.isArray(r.steps) || !r.metrics) {
      throw Error("Записи не соответствуют плану пилота.");
    }
    const group = record.task + " · повтор " + record.repeat;
    const key = group + record.configuration;
    if (seen.has(key)) throw Error("В записи пилота повторяется запуск одной конфигурации.");
    seen.add(key);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(record);
  }
  if (seen.size > plan.runs) throw Error("Количество записей превышает план.");
  element("pilot-status").textContent = (seen.size === plan.runs ? "Запись пилота" : "Частичная запись") +
    " · " + seen.size + " из " + plan.runs + " · " + plan.model + " · " + plan.evaluator_version;
  element("pilot-body").hidden = !seen.size;
  if (!seen.size) return;
  const tasks = element("pilot-task");
  tasks.replaceChildren(...[...groups.keys()].sort().map(key => new Option(key, key)));
  function selectTask() {
    const group = groups.get(tasks.value);
    element("pilot-question").textContent = group[0].result.question;
    const list = element("pilot-list");
    list.replaceChildren();
    for (const [id, name] of Object.entries(architectures)) {
      const rec = group.find(row => row.configuration === id);
      const tr = list.insertRow();
      if (!rec) {
        tr.append(tag("td", name));
        const cell = tr.insertCell(); cell.colSpan = 4; cell.textContent = "Нет записи";
        continue;
      }
      const button = tag("button", name);
      button.type = "button";
      button.addEventListener("click", () => {
        for (const item of list.querySelectorAll("button")) item.setAttribute("aria-pressed", String(item === button));
        showRecord(rec);
      });
      const score = rec.assessment, metrics = rec.result.metrics;
      tr.insertCell().append(button);
      tr.append(tag("td", score.first_candidate_success == null ? "Неприменимо" : score.first_candidate_success ? "Верно" : "Ошибка"),
        tag("td", score.final_success ? "Успех" : "Неуспех"),
        tag("td", metrics.seconds == null ? "неизвестно" : numbers.format(metrics.seconds)),
        tag("td", pilotCost(metrics)));
    }
    list.querySelector("button")?.click();
  }
  tasks.onchange = selectTask;
  selectTask();
}

function initPilot(archive) {
  document.title = "Разбор пилота · Salesbench";
  element("analysis").hidden = true;
  element("pilot").hidden = false;
  document.querySelector(".history-panel").hidden = true;
  const link = element("pilot-link");
  if (archive) link.hidden = true;
  else { link.textContent = "Анализ продаж"; link.href = "/"; }
  function failed(error) {
    chartObserver?.disconnect();
    element("pilot-body").hidden = true;
    element("pilot-status").textContent = "Не удалось открыть пилот. " + error.message;
  }
  if (archive) {
    try {
      const data = JSON.parse(archive.textContent);
      showPilot(data.plan, data.records);
    } catch (error) { failed(error); }
  }
  element("pilot-files").addEventListener("change", async event => {
    try {
      const files = Array.from(event.target.files);
      const plan = files.find(file => file.name === "plan.json");
      const runs = files.find(file => file.name === "runs.jsonl");
      if (!plan || !runs) throw Error("Выберите вместе plan.json и runs.jsonl.");
      const lines = (await runs.text()).split(/\r?\n/).filter(line => line.trim());
      showPilot(JSON.parse(await plan.text()), lines.map(line => JSON.parse(line)));
    } catch (error) { failed(error); }
  });
}

const archive = element("archive");
if (archive || new URLSearchParams(location.search).get("view") === "pilot") initPilot(archive);
else initAnalysis();
