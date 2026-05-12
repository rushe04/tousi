const form = document.querySelector("#analysis-form");
const symbolInput = document.querySelector("#symbol");
const saveButton = document.querySelector("#save");
const statusEl = document.querySelector("#status");
const apiStatusEl = document.querySelector("#api-status");
const metricsOutput = document.querySelector("#metrics-output");
const sourcesOutput = document.querySelector("#sources-output");
const canvas = document.querySelector("#preview");
const ctx = canvas.getContext("2d");

const character = new Image();
character.src = "/assets/character.jpg";

let latestAnalysis = null;

character.addEventListener("load", () => {
  drawEmptyPreview();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  await analyze();
});

saveButton.addEventListener("click", async () => {
  if (!latestAnalysis) return;
  setStatus("保存しています...");
  try {
    const response = await fetch("/api/save-image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        imageData: canvas.toDataURL("image/png"),
        analysis: latestAnalysis,
      }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "保存に失敗しました。");
    setStatus(`保存しました: ${payload.png} / ${payload.json}`);
  } catch (error) {
    setStatus(error.message, true);
  }
});

async function analyze() {
  const metrics = [...form.querySelectorAll('input[name="metric"]:checked')].map((item) => item.value);
  const payload = {
    symbol: symbolInput.value.trim(),
    metrics,
    length: document.querySelector("#length").value,
    tone: document.querySelector("#tone").value,
  };

  saveButton.disabled = true;
  latestAnalysis = null;
  setStatus("取得しています...");

  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const analysis = await response.json();
    if (!response.ok) throw new Error(analysis.error || "生成に失敗しました。");
    latestAnalysis = analysis;
    renderAnalysis(analysis);
    drawAnalysis(analysis);
    saveButton.disabled = false;
    setStatus("プレビューを生成しました。");
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function loadConfig() {
  try {
    const response = await fetch("/api/config");
    const config = await response.json();
    renderApiStatus(config.env);
  } catch {
    renderApiStatus({});
  }
}

function renderAnalysis(analysis) {
  renderApiStatus(analysis.env);
  metricsOutput.innerHTML = "";
  sourcesOutput.innerHTML = "";

  for (const metric of analysis.metrics) {
    const row = document.createElement("div");
    row.className = "metric-row";
    const note = metric.note ? `<small>${escapeHtml(metric.note)}</small>` : "";
    const asOf = metric.as_of ? `<small>基準: ${escapeHtml(metric.as_of)} / ${escapeHtml(metric.source || "")}</small>` : "";
    row.innerHTML = `<b>${escapeHtml(metric.label)}</b><span>${escapeHtml(metric.display_value)}${escapeHtml(metric.unit || "")}${asOf}${note}</span>`;
    metricsOutput.appendChild(row);
  }

  if (analysis.problems?.length) {
    for (const problem of analysis.problems) {
      const row = document.createElement("div");
      row.className = "metric-row";
      row.innerHTML = `<b>${escapeHtml(problem.source)}</b><span>${escapeHtml(problem.message)}</span>`;
      metricsOutput.appendChild(row);
    }
  }

  if (analysis.sources?.length) {
    const title = document.createElement("strong");
    title.textContent = "出典";
    sourcesOutput.appendChild(title);
    for (const source of analysis.sources) {
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = source.name;
      sourcesOutput.appendChild(link);
    }
  }
}

function renderApiStatus(env) {
  const labels = {
    JQUANTS_API_KEY: "J-Quants",
    EDINETDB_API_KEY: "EDINET DB",
    OPENAI_API_KEY: "OpenAI",
  };
  apiStatusEl.innerHTML = "";
  for (const [key, label] of Object.entries(labels)) {
    const isSet = Boolean(env?.[key]);
    const item = document.createElement("div");
    item.className = `api-pill ${isSet ? "" : "missing"}`;
    item.innerHTML = `<span>${label}</span><strong>${isSet ? "設定済み" : "未設定"}</strong>`;
    apiStatusEl.appendChild(item);
  }
}

function drawEmptyPreview() {
  drawBase();
  drawBoard("銘柄コードと指標を選んで生成", ["データ取得後、ここに指標が入ります。"]);
  drawBubble(["数字は後からCanvasで重ねるので、説明画像の文字は崩れません。"]);
  drawFooter("学習用の情報整理です。投資助言ではありません。");
}

function drawAnalysis(analysis) {
  drawBase();
  const title = `${analysis.company_name} (${analysis.symbol})`;
  const metricLines = analysis.metrics.map((metric) => {
    const unit = metric.unit || "";
    const suffix = metric.as_of ? `  ${metric.as_of}` : "";
    return `${metric.label}: ${metric.display_value}${unit}${suffix}`;
  });
  drawBoard(title, metricLines);
  drawBubble(wrapParagraphForCanvas(analysis.explanation, 31).slice(0, 9));

  const sourceNames = (analysis.sources || []).map((source) => source.name).join(" / ");
  const footer = `${analysis.generated_at}  出典: ${sourceNames}  ${analysis.disclaimer}`;
  drawFooter(footer);
}

function drawBase() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (character.complete && character.naturalWidth) {
    ctx.drawImage(character, 0, 0, canvas.width, canvas.height);
  } else {
    const gradient = ctx.createLinearGradient(0, 0, canvas.width, canvas.height);
    gradient.addColorStop(0, "#dce8ef");
    gradient.addColorStop(1, "#f1dce1");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  ctx.fillStyle = "rgba(12, 18, 24, 0.16)";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
}

function drawBoard(title, lines) {
  const x = 46;
  const y = 118;
  const width = 392;
  const height = 770;
  roundRect(x, y, width, height, 24, "rgba(21, 45, 43, 0.88)", "rgba(255, 255, 255, 0.42)");

  ctx.fillStyle = "#ffffff";
  ctx.font = 'bold 30px "Yu Gothic", "Meiryo", sans-serif';
  drawWrappedText(title, x + 24, y + 56, width - 48, 38, 2);

  ctx.strokeStyle = "rgba(255,255,255,0.35)";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x + 24, y + 112);
  ctx.lineTo(x + width - 24, y + 112);
  ctx.stroke();

  let cursorY = y + 156;
  ctx.font = '24px "Yu Gothic", "Meiryo", sans-serif';
  for (const line of lines.slice(0, 10)) {
    const wrapped = wrapText(line, width - 50);
    for (const segment of wrapped.slice(0, 2)) {
      ctx.fillStyle = "#f5fbf8";
      ctx.fillText(segment, x + 24, cursorY);
      cursorY += 34;
    }
    cursorY += 12;
    if (cursorY > y + height - 42) break;
  }
}

function drawBubble(lines) {
  const x = 62;
  const y = 1034;
  const width = 900;
  const height = 352;
  roundRect(x, y, width, height, 28, "rgba(255, 255, 255, 0.92)", "rgba(96, 36, 52, 0.26)");

  ctx.fillStyle = "#b9536a";
  ctx.font = 'bold 30px "Yu Gothic", "Meiryo", sans-serif';
  ctx.fillText("ここがポイント", x + 32, y + 54);

  ctx.fillStyle = "#1b1f24";
  ctx.font = '25px "Yu Gothic", "Meiryo", sans-serif';
  let cursorY = y + 100;
  for (const line of lines) {
    const wrapped = wrapText(line, width - 64);
    for (const segment of wrapped) {
      ctx.fillText(segment, x + 32, cursorY);
      cursorY += 34;
      if (cursorY > y + height - 36) return;
    }
  }
}

function drawFooter(text) {
  const x = 48;
  const y = 1448;
  const width = 928;
  roundRect(x, y - 34, width, 62, 16, "rgba(255,255,255,0.76)", "rgba(30,40,50,0.12)");
  ctx.fillStyle = "#35404a";
  ctx.font = '18px "Yu Gothic", "Meiryo", sans-serif';
  const lines = wrapText(text, width - 30);
  ctx.fillText(lines[0] || "", x + 15, y);
  if (lines[1]) ctx.fillText(lines[1], x + 15, y + 22);
}

function roundRect(x, y, width, height, radius, fill, stroke) {
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + width, y, x + width, y + height, radius);
  ctx.arcTo(x + width, y + height, x, y + height, radius);
  ctx.arcTo(x, y + height, x, y, radius);
  ctx.arcTo(x, y, x + width, y, radius);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
}

function drawWrappedText(text, x, y, maxWidth, lineHeight, maxLines = 20) {
  const lines = wrapText(text, maxWidth);
  lines.slice(0, maxLines).forEach((line, index) => {
    ctx.fillText(line, x, y + index * lineHeight);
  });
}

function wrapParagraphForCanvas(text, approxChars) {
  const normalized = String(text || "").replace(/\s+/g, " ");
  const chunks = [];
  for (let index = 0; index < normalized.length; index += approxChars) {
    chunks.push(normalized.slice(index, index + approxChars));
  }
  return chunks;
}

function wrapText(text, maxWidth) {
  const result = [];
  let line = "";
  for (const char of String(text || "")) {
    const candidate = line + char;
    if (ctx.measureText(candidate).width > maxWidth && line) {
      result.push(line);
      line = char;
    } else {
      line = candidate;
    }
  }
  if (line) result.push(line);
  return result;
}

function setStatus(message, isError = false) {
  statusEl.textContent = message;
  statusEl.classList.toggle("error", isError);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

loadConfig();
