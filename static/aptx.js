const MOBILE_QUERY = "(max-width: 600px)";

let questions = [];
let current = 0;
let userAnswers = [];
let results = [];
let pending = [];
let quizDone = false;
let mcqOptionOrder = [];

function escapeHtml(s) {
    return String(s ?? "")
        .replace(/&/g, "&amp;").replace(/</g, "&lt;")
        .replace(/>/g, "&gt;").replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

function toPublicUrl(p) {
    if (!p) return "";
    let s = String(p).trim().replace(/\\/g, "/");
    if (s.startsWith("static/")) s = s.slice("static/".length);
    if (!s.startsWith("/")) s = "/" + s;
    return "/static" + (s.startsWith("/static/") ? s.slice("/static".length) : s);
}

function renderQuestionHtml(q) {
    const escaped = escapeHtml(q?.q ?? q?.question ?? "");
    const imgs = Array.isArray(q?.imgs) ? q.imgs : [];
    return escaped.replace(/img\[(\d+)\]/g, (match, n) => {
        const src = imgs[Number(n)];
        return src ? `<img class="inline-q-img" src="${escapeHtml(toPublicUrl(src))}" alt="${match}" />` : match;
    });
}

function ansSet(value) {
    if (value === null || value === undefined) return new Set();
    if (Array.isArray(value)) {
        return new Set(value.map(v => String(v).trim().toUpperCase()).filter(Boolean));
    }
    const s = String(value).trim().toUpperCase();
    if (!s) return new Set();
    if (/^[A-H]{2,}$/.test(s)) return new Set(s.split(""));
    return new Set(s.split(/[,\s]+/).filter(Boolean));
}

function isMultiAnswer(q) {
    return q?.multi === true;
}

function questionOptions(q) {
    return q.opts || q.op || {};
}

function shuffleInPlace(arr) {
    for (let i = arr.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [arr[i], arr[j]] = [arr[j], arr[i]];
    }
}

function buildMcqOptionOrder() {
    mcqOptionOrder = questions.map(q => {
        if (q.type === "short") return null;
        const opts = questionOptions(q);
        const entries = Object.keys(opts)
            .map(k => [String(k).toUpperCase(), opts[k]])
            .sort(([a], [b]) => a.localeCompare(b));
        const displayKeys = entries.map(([k]) => k);
        shuffleInPlace(entries);
        const displayToOriginal = {};
        const pairs = displayKeys.map((displayKey, i) => {
            const [originalKey, label] = entries[i];
            displayToOriginal[displayKey] = originalKey;
            return [displayKey, label];
        });
        return { pairs, displayToOriginal };
    });
}

function toStoredLetter(displayLetter) {
    const d = String(displayLetter ?? "").trim().toUpperCase();
    return mcqOptionOrder[current]?.displayToOriginal?.[d] ?? d;
}

function showDialog(message) {
    document.getElementById("dialog-message").textContent = message;
    document.getElementById("dialog").style.display = "flex";
}

document.getElementById("dialog-close").onclick = () => {
    document.getElementById("dialog").style.display = "none";
};

async function postJson(url, payload) {
    const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => null);
    if (res.status === 401) {
        window.location.href = DASHBOARD_URL;
        throw new Error("Phiên đăng nhập đã hết.");
    }
    if (!res.ok || !data) throw new Error(data?.error || "Không kết nối được máy chủ, vui lòng thử lại.");
    return data;
}

function toResult(data) {
    return { correct: Boolean(data.correct), answer: ansSet(data.answer), keywords: data.answer || [], note: data.note || "" };
}

async function loadQuestions() {
    let data;
    try {
        const res = await fetch(QUESTIONS_URL);
        if (!res.ok) throw new Error();
        data = await res.json();
    } catch {
        showDialog("Không tải được đề thi, vui lòng tải lại trang.");
        return;
    }
    questions = Array.isArray(data) ? data : [];
    current = 0;
    userAnswers = new Array(questions.length).fill(undefined);
    results = new Array(questions.length).fill(undefined);
    pending = new Array(questions.length).fill(false);
    quizDone = false;
    buildMcqOptionOrder();
    collapseQNavMobile();

    document.querySelector(".question-area").style.display = "";
    document.querySelector(".navigation").style.display = "";
    document.querySelector(".score-area").style.display = "none";

    buildNavGrid();
    renderQuestion();
}

async function checkAnswer(index, answer) {
    if (pending[index] || results[index]) return;
    userAnswers[index] = answer;
    pending[index] = true;
    rerenderIfCurrent(index);
    try {
        const data = await postJson(CHECK_URL, { id: questions[index].id, answer });
        results[index] = toResult(data);
    } catch (error) {
        userAnswers[index] = undefined;
        showDialog(error.message);
    } finally {
        pending[index] = false;
        rerenderIfCurrent(index);
    }
}

function rerenderIfCurrent(index) {
    if (index === current) renderQuestion();
    else refreshNavGrid();
}

function buildNavGrid() {
    const grid = document.getElementById("q-nav-grid");
    grid.innerHTML = "";
    questions.forEach((q, idx) => {
        const btn = document.createElement("button");
        btn.className = "q-num pending";
        btn.textContent = idx + 1;
        btn.dataset.index = idx;
        btn.onclick = () => {
            current = idx;
            showQuestionArea();
            renderQuestion();
            collapseQNavMobile();
        };
        grid.appendChild(btn);
    });
    document.getElementById("counter-total").textContent = questions.length;
}

function refreshNavGrid() {
    document.querySelectorAll("#q-nav-grid .q-num").forEach(el => {
        const idx = Number(el.dataset.index);
        el.classList.remove("done", "current", "correct", "incorrect");
        if (quizDone) {
            el.classList.add(results[idx]?.correct ? "correct" : "incorrect");
            if (idx === current) el.classList.add("current");
        } else if (idx === current) {
            el.classList.add("current");
        } else if (userAnswers[idx] !== undefined) {
            el.classList.add("done");
        }
    });
    updateProgress();
}

function updateQuizNavPullMeta() {
    const meta = document.getElementById("q-nav-pull-meta");
    if (meta) meta.textContent = questions.length ? `Câu ${current + 1} / ${questions.length}` : "";
}

function collapseQNavMobile() {
    const nav = document.getElementById("q-nav");
    const pull = document.getElementById("q-nav-pull");
    if (!nav || !pull || !window.matchMedia(MOBILE_QUERY).matches) return;
    nav.classList.remove("q-nav--open");
    pull.setAttribute("aria-expanded", "false");
}

function initQuizNavMobile() {
    const nav = document.getElementById("q-nav");
    const pull = document.getElementById("q-nav-pull");
    if (!nav || !pull) return;
    const mq = window.matchMedia(MOBILE_QUERY);
    pull.addEventListener("click", () => {
        if (!mq.matches) return;
        pull.setAttribute("aria-expanded", nav.classList.toggle("q-nav--open") ? "true" : "false");
    });
    mq.addEventListener("change", () => {
        if (mq.matches) return;
        nav.classList.remove("q-nav--open");
        pull.setAttribute("aria-expanded", "false");
    });
}

function noteHtml(result) {
    return result?.note
        ? `<div class="answer-note"><i class="fa-solid fa-lightbulb"></i> ${escapeHtml(result.note)}</div>`
        : "";
}

function typeBadge(q) {
    if (q.type === "short") return `<span class="badge">Tự luận</span>`;
    if (isMultiAnswer(q)) return `<span class="badge multi"><i class="fa-solid fa-list-check"></i> Nhiều đáp án</span>`;
    return `<span class="badge">Trắc nghiệm</span>`;
}

function renderShort(q, header) {
    const result = results[current];
    const locked = quizDone;
    const verdict = result && quizDone
        ? `<div class="answer-note ${result.correct ? "is-correct" : "is-incorrect"}">
               <i class="fa-solid ${result.correct ? "fa-circle-check" : "fa-circle-xmark"}"></i>
               Từ khoá cần có: ${escapeHtml(result.keywords.join(", ") || "---")}
           </div>${noteHtml(result)}`
        : "";
    return `${header}
        <div class="short-answer">
            <input type="text" id="short-answer" placeholder="Nhập câu trả lời..."
                   value="${escapeHtml(userAnswers[current] || "")}" autocomplete="off" ${locked ? "disabled" : ""}>
        </div>
        ${verdict}`;
}

function renderMcq(q, header) {
    const result = results[current];
    const isPending = pending[current];
    const locked = Boolean(result) || isPending || quizDone;
    const multi = isMultiAnswer(q);
    const userSet = ansSet(userAnswers[current]);
    const correctSet = result?.answer ?? new Set();
    const order = mcqOptionOrder[current];

    const optionsHtml = order.pairs.map(([displayKey, label]) => {
        const original = order.displayToOriginal[displayKey];
        let cls = "option";
        let icon = "";
        if (result) {
            if (correctSet.has(original)) {
                cls += " correct";
                icon = '<i class="ans-icon fa-solid fa-circle-check"></i>';
            } else if (userSet.has(original)) {
                cls += " incorrect";
                icon = '<i class="ans-icon fa-solid fa-circle-xmark"></i>';
            }
        } else if (userSet.has(original)) {
            cls += " selected";
            icon = isPending
                ? '<i class="ans-icon fa-solid fa-spinner fa-spin"></i>'
                : '<i class="ans-icon fa-solid fa-check"></i>';
        }
        return `
            <button class="${cls}" data-opt="${escapeHtml(displayKey)}" ${locked ? "disabled" : ""}>
                <span class="opt-key">${escapeHtml(displayKey)}</span>
                <span class="opt-label">${escapeHtml(label)}</span>
                ${icon}
            </button>`;
    }).join("");

    const interactiveMulti = multi && !locked;
    return `${header}
        ${interactiveMulti ? `<div class="multi-hint"><i class="fa-solid fa-circle-info"></i> Câu hỏi có <b>nhiều đáp án đúng</b> - chọn tất cả các đáp án bạn cho là đúng rồi nhấn <b>Xác nhận</b>.</div>` : ""}
        <div class="options">${optionsHtml}</div>
        ${interactiveMulti ? `<div class="multi-submit"><button id="multi-confirm-btn" disabled><i class="fa-solid fa-check"></i> Xác nhận đáp án</button></div>` : ""}
        ${noteHtml(result)}`;
}

function wireMcq(area, q) {
    const index = current;
    const buttons = area.querySelectorAll(".option:not([disabled])");
    if (!isMultiAnswer(q)) {
        buttons.forEach(btn => {
            btn.onclick = () => checkAnswer(index, toStoredLetter(btn.dataset.opt));
        });
        return;
    }
    const confirmBtn = area.querySelector("#multi-confirm-btn");
    buttons.forEach(btn => {
        btn.onclick = () => {
            const selected = btn.classList.toggle("selected");
            btn.querySelector(".ans-icon")?.remove();
            if (selected) btn.insertAdjacentHTML("beforeend", '<i class="ans-icon fa-solid fa-check"></i>');
            confirmBtn.disabled = !area.querySelector(".option.selected");
        };
    });
    confirmBtn.onclick = () => {
        const chosen = [...area.querySelectorAll(".option.selected")].map(b => toStoredLetter(b.dataset.opt));
        if (!chosen.length) return showDialog("Hãy chọn ít nhất 1 đáp án!");
        checkAnswer(index, chosen);
    };
}

function renderQuestion() {
    if (!questions.length) return;
    const q = questions[current];
    const area = document.querySelector(".question-area");
    const imgHtml = q.img
        ? `<div class="question-img"><img src="${escapeHtml(toPublicUrl(q.img))}" alt="img"/></div>`
        : "";
    const header = `
        <div class="question-number">${typeBadge(q)} Câu ${current + 1} / ${questions.length}</div>
        <div class="question-text">${renderQuestionHtml(q)}</div>
        ${imgHtml}`;

    if (q.type === "short") {
        area.innerHTML = renderShort(q, header);
        const input = document.getElementById("short-answer");
        input.oninput = () => {
            userAnswers[current] = input.value.trim() ? input.value : undefined;
            refreshNavGrid();
        };
    } else {
        area.innerHTML = renderMcq(q, header);
        wireMcq(area, q);
    }

    document.getElementById("counter-current").textContent = current + 1;
    updateNav();
    refreshNavGrid();
    updateQuizNavPullMeta();
}

function updateNav() {
    const isLast = current === questions.length - 1;
    document.getElementById("prevBtn").disabled = current === 0;
    document.getElementById("nextBtn").innerHTML = isLast && !quizDone
        ? `<i class="fa-solid fa-flag-checkered"></i> Nộp bài`
        : `Tiếp <i class="fa-solid fa-chevron-right"></i>`;
    document.getElementById("nextBtn").disabled = quizDone && isLast;
    const hint = document.getElementById("nav-skip-hint");
    hint.style.display = quizDone ? "none" : "";
    hint.textContent = isLast
        ? "Có thể nộp bài khi còn câu chưa trả lời."
        : "Có thể bỏ qua câu chưa trả lời — nhấn Tiếp.";
}

function updateProgress() {
    const answered = userAnswers.filter(v => v !== undefined).length;
    const pct = questions.length ? Math.round((answered / questions.length) * 100) : 0;
    document.querySelector(".progress").style.width = pct + "%";
}

document.getElementById("prevBtn").onclick = () => {
    if (current > 0) { current--; renderQuestion(); }
};

document.getElementById("nextBtn").onclick = () => {
    if (current < questions.length - 1) { current++; renderQuestion(); }
    else if (!quizDone) finishQuiz();
};

function answersById() {
    return Object.fromEntries(questions.map((q, idx) => [q.id, userAnswers[idx] ?? ""]));
}

function showQuestionArea() {
    document.querySelector(".score-area").style.display = "none";
    document.querySelector(".question-area").style.display = "";
    document.querySelector(".navigation").style.display = "";
}

async function finishQuiz() {
    const nextBtn = document.getElementById("nextBtn");
    nextBtn.disabled = true;
    let data;
    try {
        data = await postJson(SUBMIT_URL, answersById());
    } catch (error) {
        nextBtn.disabled = false;
        showDialog(`Chưa nộp được bài: ${error.message}`);
        return;
    }

    quizDone = true;
    const indexById = new Map(questions.map((q, idx) => [String(q.id), idx]));
    for (const detail of data.details || []) {
        const idx = indexById.get(String(detail.id));
        if (idx !== undefined) results[idx] = toResult(detail);
    }
    showScore(data);
}

function showScore({ score, correct, total, ungraded }) {
    const passing = score >= 50;
    const skippedNote = ungraded ? ` · ${ungraded} câu chưa có đáp án, không tính điểm` : "";
    const scoreArea = document.querySelector(".score-area");
    scoreArea.innerHTML = `
        <div class="final-score-box">
            <div class="dialog-icon" style="background:${passing ? "#dcfce7" : "#fee2e2"};color:${passing ? "#16a34a" : "#dc2626"};margin:0 auto 10px;">
                <i class="fa-solid ${passing ? "fa-trophy" : "fa-face-frown"}"></i>
            </div>
            <h3>${passing ? "Chúc mừng!" : "Cố gắng thêm nhé!"}</h3>
            <div class="score-big">${(score / 10).toFixed(1)} / 10</div>
            <p class="score-sub">${correct}/${total} câu đúng (${score}%)${skippedNote}</p>
            <div class="score-actions">
                <button id="retryBtn" class="nav-btn"><i class="fa-solid fa-rotate"></i> Làm lại</button>
                <button id="reviewBtn" class="nav-btn ghost"><i class="fa-solid fa-list"></i> Xem lại bài</button>
                <button id="backBtn" class="nav-btn ghost"><i class="fa-solid fa-house"></i> Về Dashboard</button>
            </div>
        </div>`;
    scoreArea.style.display = "block";
    document.querySelector(".question-area").style.display = "none";
    document.querySelector(".navigation").style.display = "none";
    refreshNavGrid();
    updateQuizNavPullMeta();

    document.getElementById("retryBtn").onclick = loadQuestions;
    document.getElementById("backBtn").onclick = () => { window.location.href = DASHBOARD_URL; };
    document.getElementById("reviewBtn").onclick = () => {
        current = 0;
        showQuestionArea();
        renderQuestion();
    };
}

window.addEventListener("DOMContentLoaded", () => {
    initQuizNavMobile();
    loadQuestions();
});
