/**
 * TÊN WEBAPP: AI ĐƯỢC LÌ XÌ
 * MÀN HÌNH CHỌN MODE -> Quizz đố vui | Chọn số lì xì | Vòng quay -> Màn hình chúc mừng
 *
 * MODE QUIZZ:
 * 1. Màn hình chọn tuổi (từ 3 tuổi đến Đại học, không gom nhóm, chủ đề tự do)
 * 2. Màn hình quizz (câu hỏi + 4 đáp án A, B, C, D)
 * 3. Màn hình chúc mừng (mức thưởng lấy từ cấu hình admin + nút quay lại)
 */

// Global State
const state = {
  currentAge: 3,
  currentQuestion: null,
  totalLixi: parseInt(localStorage.getItem('lixi_balance') || '0', 10),
  soundEnabled: localStorage.getItem('lixi_sound') !== 'false',
  isAnswered: false,
  config: window.LIXI_CONFIG,
  mode: 'quiz',
};

// -----------------------------------------------------------
// 1. SOUND EFFECTS (Web Audio API Synthesizer)
// -----------------------------------------------------------
let audioCtx = null;

function getAudioContext() {
  if (!audioCtx) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (AudioContextClass) audioCtx = new AudioContextClass();
  }
  if (audioCtx && audioCtx.state === 'suspended') {
    audioCtx.resume();
  }
  return audioCtx;
}

function playSound(type) {
  if (!state.soundEnabled) return;
  try {
    const ctx = getAudioContext();
    if (!ctx) return;
    const now = ctx.currentTime;

    if (type === 'click') {
      // Cheerful pop
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.setValueAtTime(650, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.08);
      gain.gain.setValueAtTime(0.15, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.08);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.08);
    } else if (type === 'correct') {
      // Celebratory cheerful fanfare
      [523.25, 659.25, 783.99, 1046.50].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, now + idx * 0.1);
        gain.gain.setValueAtTime(0.2, now + idx * 0.1);
        gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.1 + 0.35);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.1);
        osc.stop(now + idx * 0.1 + 0.35);
      });
    } else if (type === 'tick') {
      // Tiếng kim chạm vạch vòng quay
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'square';
      osc.frequency.setValueAtTime(1100, now);
      gain.gain.setValueAtTime(0.05, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.03);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.03);
    } else if (type === 'wrong') {
      // Gentle boing
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sawtooth';
      osc.frequency.setValueAtTime(320, now);
      osc.frequency.exponentialRampToValueAtTime(180, now + 0.25);
      gain.gain.setValueAtTime(0.12, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.25);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.25);
    }
  } catch (e) {
    console.warn('Audio error:', e);
  }
}

// -----------------------------------------------------------
// 2. SCREEN NAVIGATION
// -----------------------------------------------------------
function showScreen(screenId) {
  document.querySelectorAll('.screen-container').forEach(el => {
    el.classList.remove('active');
  });
  const target = document.getElementById(screenId);
  if (target) {
    target.classList.add('active');
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function showLoading(show, message = 'AI đang chuẩn bị câu đố...') {
  const overlay = document.getElementById('loading-overlay');
  const desc = document.getElementById('loading-desc');
  if (desc) desc.textContent = message;
  if (overlay) overlay.style.display = show ? 'flex' : 'none';
}

// -----------------------------------------------------------
// 3. INITIALIZATION
// -----------------------------------------------------------
document.addEventListener('DOMContentLoaded', () => {
  updateBalanceDisplay();
  initSoundToggle();
  initKeyboardNav();
  initWheel();
  if ('speechSynthesis' in window) {
    window.speechSynthesis.getVoices();
    window.speechSynthesis.onvoiceschanged = () => {
      window.speechSynthesis.getVoices();
    };
  }
});

function updateBalanceDisplay() {
  const el = document.getElementById('lixi-balance-text');
  if (el) {
    el.textContent = `${state.totalLixi.toLocaleString('vi-VN')} đ`;
  }
}

function initSoundToggle() {
  const btn = document.getElementById('btn-sound-toggle');
  if (!btn) return;
  btn.textContent = state.soundEnabled ? '🔊' : '🔇';
  btn.addEventListener('click', () => {
    state.soundEnabled = !state.soundEnabled;
    localStorage.setItem('lixi_sound', state.soundEnabled);
    btn.textContent = state.soundEnabled ? '🔊' : '🔇';
    if (state.soundEnabled) playSound('click');
  });
}

// -----------------------------------------------------------
// 4. MÀN HÌNH 1 -> MÀN HÌNH 2: CHỌN ĐÚNG TUỔI & TẠO QUIZZ
// -----------------------------------------------------------
async function selectExactAge(age) {
  playSound('click');
  state.isAnswered = false;
  stopReadQuiz();
  if ('speechSynthesis' in window) {
    window.speechSynthesis.resume();
  }
  state.currentAge = parseInt(age, 10);
  
  // Wipe previous question content so the new question is always fresh
  const questionEl = document.getElementById('quiz-question-text');
  const optionsEl = document.getElementById('quiz-options-wrapper');
  if (questionEl) questionEl.textContent = 'Đang tải câu đố mới...';
  if (optionsEl) optionsEl.innerHTML = '';

  showLoading(true, 'Đang chuẩn bị câu đố mới cho bạn...');

  try {
    const res = await fetch('/api/quiz/generate?_t=' + Date.now(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      cache: 'no-store',
      body: JSON.stringify({ age: state.currentAge })
    });

    if (!res.ok) throw new Error('API error');
    const question = await res.json();
    state.currentQuestion = question;

    renderQuizScreen(question);
    showLoading(false);
    showScreen('screen-quiz');
  } catch (err) {
    showLoading(false);
    console.error('Quiz generation error:', err);
    alert('Không thể tải câu đố lúc này, vui lòng thử lại nhé!');
    showScreen('screen-age');
  }
}

// -----------------------------------------------------------
// 5. MÀN HÌNH 2: RENDER CÂU HỎI + 4 ĐÁP ÁN A, B, C, D
// -----------------------------------------------------------
function renderQuizScreen(q) {
  state.isAnswered = false;
  document.getElementById('quiz-age-pill-text').textContent = `🎈 ${q.age_label || (q.age + ' Tuổi')}`;
  document.getElementById('quiz-question-text').textContent = q.question;

  const container = document.getElementById('quiz-options-wrapper');
  container.innerHTML = '';

  q.options.forEach(opt => {
    const btn = document.createElement('button');
    btn.className = 'quiz-opt-btn';
    btn.dataset.key = opt.key;
    btn.innerHTML = `
      <div class="opt-letter">${opt.key}</div>
      <div class="opt-text">${escapeHtml(opt.text)}</div>
    `;
    btn.addEventListener('click', () => handleSelectOption(opt.key, btn));
    container.appendChild(btn);
  });

  // Tự động đọc to câu hỏi và 4 đáp án ngay khi load câu hỏi (chỉ đọc nếu người dùng chưa chọn đáp án)
  if (autoReadTimer) {
    clearTimeout(autoReadTimer);
    autoReadTimer = null;
  }
  autoReadTimer = setTimeout(() => {
    if (state.config.quiz.auto_read && !state.isAnswered && state.currentQuestion === q) {
      readQuizAloud();
    }
  }, 200);
}

// -----------------------------------------------------------
// 6. XỬ LÝ ĐÁP ÁN -> CHUYỂN QUA MÀN HÌNH 3 (CHÚC MỪNG)
// -----------------------------------------------------------
async function handleSelectOption(selectedKey, clickedBtn) {
  const q = state.currentQuestion;
  if (!q || state.isAnswered) return;
  state.isAnswered = true;

  // NGƯNG ĐỌC NGAY LẬP TỨC KHI CHỌN ĐÁP ÁN
  stopReadQuiz();
  setTimeout(stopReadQuiz, 50);
  setTimeout(stopReadQuiz, 150);

  // Disable all options
  document.querySelectorAll('.quiz-opt-btn').forEach(b => b.disabled = true);

  const isCorrect = (selectedKey.toUpperCase() === q.answer.toUpperCase());
  const reward = isCorrect ? q.reward_correct : q.reward_wrong;

  if (isCorrect) {
    clickedBtn.classList.add('is-correct');
    playSound('correct');
    triggerConfetti();
  } else {
    clickedBtn.classList.add('is-wrong');
    playSound('wrong');
    // Highlight correct answer
    document.querySelectorAll('.quiz-opt-btn').forEach(b => {
      if (b.dataset.key === q.answer) b.classList.add('is-correct');
    });
  }

  // Update total money
  addReward(reward);

  // Transition to Screen 3 after 600ms
  setTimeout(() => {
    if (state.currentQuestion !== q) return; // đã rời màn quizz
    renderCongratScreen(isCorrect, q, reward);
    showScreen('screen-congrat');
  }, 650);
}

// -----------------------------------------------------------
// 7. MÀN HÌNH 3: CHÚC MỪNG & LÌ XÌ + NÚT QUAY LẠI
// -----------------------------------------------------------
function renderCongratScreen(isCorrect, q, reward) {
  const iconBox = document.getElementById('congrat-icon-box');
  const titleEl = document.getElementById('congrat-title-text');
  const prizeEl = document.getElementById('congrat-prize-text');
  const detailEl = document.getElementById('congrat-detail-text');
  detailEl.hidden = false;
  document.getElementById('btn-play-again').textContent = 'Quay Lại Chọn Tuổi ↩';

  // Find correct option text
  const correctOpt = (q.options || []).find(o => o.key.toUpperCase() === q.answer.toUpperCase());
  const correctText = correctOpt ? correctOpt.text : '';

  // Display question header block at top of explanation card
  const questionHeaderHtml = `
    <div style="margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1.5px dashed #cbd5e1; text-align: left;">
      <div style="font-size: 0.8rem; font-weight: 800; color: #64748b; text-transform: uppercase; margin-bottom: 4px;">❓ Câu hỏi:</div>
      <div style="font-size: 1.15rem; font-weight: 800; color: #1e293b; line-height: 1.45; white-space: pre-line;">${escapeHtml(q.question)}</div>
    </div>
  `;

  if (isCorrect) {
    iconBox.innerHTML = `
      <div class="lixi-coin-badge">🧧</div>
      <div class="lixi-tag-name">CHÍNH XÁC</div>
    `;
    titleEl.textContent = '🎉 CHÚC MỪNG BẠN ĐÃ TRẢ LỜI ĐÚNG!';
    titleEl.style.color = '#dc2626';
    prizeEl.textContent = `${formatMoney(reward)} Lì Xì`;
    detailEl.innerHTML = `
      ${questionHeaderHtml}
      <div style="margin-bottom: 8px; text-align: left;">
        <strong>🎯 Đáp án đúng:</strong> <span style="color: #059669; font-weight: 800;">${q.answer}. ${escapeHtml(correctText)}</span>
      </div>
      <div style="text-align: left;">
        <strong>💡 Lời giải:</strong> ${escapeHtml(q.explanation || 'Bạn đã chọn đáp án vô cùng chính xác!')}
      </div>
      ${q.fun_fact ? `<div style="margin-top: 8px; text-align: left; color: #b45309;"><strong>✨ Điều thú vị:</strong> ${escapeHtml(q.fun_fact)}</div>` : ''}
    `;
  } else {
    iconBox.innerHTML = `
      <div class="lixi-coin-badge">🌸</div>
      <div class="lixi-tag-name">LÌ XÌ AN ỦI</div>
    `;
    titleEl.textContent = 'TIẾC QUÁ, CHƯA CHÍNH XÁC!';
    titleEl.style.color = '#e11d48';
    prizeEl.textContent = `${formatMoney(reward)} An Ủi`;
    detailEl.innerHTML = `
      ${questionHeaderHtml}
      <div style="margin-bottom: 8px; text-align: left;">
        <strong>🎯 Đáp án đúng:</strong> <span style="color: #dc2626; font-weight: 800;">${q.answer}. ${escapeHtml(correctText)}</span>
      </div>
      <div style="text-align: left;">
        <strong>💡 Lời giải:</strong> ${escapeHtml(q.explanation || 'Đừng nản lòng nhé, hãy thử lại ở câu tiếp theo!')}
      </div>
    `;
  }
}

// Nút "Quay Lại Chọn Tuổi" (trở lại Màn hình 1)
function returnToAgeScreen() {
  playSound('click');
  stopReadQuiz();
  state.currentQuestion = null;
  showScreen('screen-age');
}

// -----------------------------------------------------------
// 8. TEXT-TO-SPEECH (TTS): ĐỌC CÂU HỎI KÈM ĐÁP ÁN A, B, C, D
// -----------------------------------------------------------
let autoReadTimer = null;
let ttsAbortController = null;
let currentTTSAudio = null;
let isSpeaking = false;
let currentTTSId = 0;

function buildQuizSpeechText(q) {
  let text = `${q.question}. `;
  (q.options || []).forEach(opt => {
    text += `${opt.key}, ${opt.text}. `;
  });
  return text;
}

function updateReadButtonUI(speaking) {
  isSpeaking = speaking;
  const btn = document.getElementById('btn-read-quiz');
  const icon = document.getElementById('read-icon');
  const label = document.getElementById('read-label');
  if (!btn) return;
  if (speaking) {
    btn.classList.add('is-reading');
    if (icon) icon.textContent = '⏹';
    if (label) label.textContent = 'Dừng đọc';
  } else {
    btn.classList.remove('is-reading');
    if (icon) icon.textContent = '🔊';
    if (label) label.textContent = 'Đọc câu hỏi';
  }
}

function stopReadQuiz() {
  currentTTSId++; // Vô hiệu hoá mọi tác vụ async TTS đang chờ
  if (autoReadTimer) {
    clearTimeout(autoReadTimer);
    autoReadTimer = null;
  }
  if (ttsAbortController) {
    try { ttsAbortController.abort(); } catch (e) {}
    ttsAbortController = null;
  }
  if ('speechSynthesis' in window) {
    try {
      window.speechSynthesis.pause();
      window.speechSynthesis.cancel();
    } catch (e) {}
  }
  if (currentTTSAudio) {
    try {
      currentTTSAudio.pause();
      currentTTSAudio.currentTime = 0;
      currentTTSAudio.src = '';
    } catch (e) {}
    currentTTSAudio = null;
  }
  updateReadButtonUI(false);
}

function startReadQuiz() {
  if (state.isAnswered) return; // Đã trả lời thì tuyệt đối không phát âm thanh
  stopReadQuiz();
  if (state.isAnswered) return;

  const q = state.currentQuestion;
  if (!q) return;

  const thisTTSId = currentTTSId;
  const speechText = buildQuizSpeechText(q);
  updateReadButtonUI(true);

  // Strategy 1: Web Speech API (vi-VN)
  if ('speechSynthesis' in window) {
    try {
      window.speechSynthesis.cancel();
      window.speechSynthesis.resume();
      const utterance = new SpeechSynthesisUtterance(speechText);
      utterance.lang = 'vi-VN';
      const voices = window.speechSynthesis.getVoices() || [];
      const viVoice = voices.find(v => v.lang && (v.lang.startsWith('vi') || v.lang.includes('VIE')));
      if (viVoice) utterance.voice = viVoice;
      utterance.rate = 1.18; // Tốc độ đọc nhanh hơn, dứt khoát
      utterance.pitch = 1.0;

      utterance.onend = () => updateReadButtonUI(false);
      utterance.onerror = (e) => {
        if (state.isAnswered || thisTTSId !== currentTTSId) return;
        console.warn('SpeechSynthesis error, falling back to server TTS:', e);
        playServerTTS(speechText, thisTTSId);
      };
      window.speechSynthesis.speak(utterance);
      return;
    } catch (e) {
      console.warn('SpeechSynthesis exception:', e);
    }
  }

  // Strategy 2: Server-side gTTS fallback
  playServerTTS(speechText, thisTTSId);
}

function readQuizAloud() {
  startReadQuiz();
}

async function toggleReadQuiz() {
  if (isSpeaking) {
    stopReadQuiz();
  } else {
    startReadQuiz();
  }
}

async function playServerTTS(text, thisTTSId) {
  if (state.isAnswered || (thisTTSId !== undefined && thisTTSId !== currentTTSId)) return;
  try {
    ttsAbortController = new AbortController();
    const res = await fetch('/api/quiz/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
      signal: ttsAbortController.signal
    });
    if (!res.ok) throw new Error('TTS server error');
    if (state.isAnswered || (thisTTSId !== undefined && thisTTSId !== currentTTSId)) return;

    const blob = await res.blob();
    if (state.isAnswered || (thisTTSId !== undefined && thisTTSId !== currentTTSId)) return;

    const audioUrl = URL.createObjectURL(blob);
    currentTTSAudio = new Audio(audioUrl);
    currentTTSAudio.playbackRate = 1.18;
    currentTTSAudio.onended = () => updateReadButtonUI(false);
    currentTTSAudio.onerror = () => updateReadButtonUI(false);
    await currentTTSAudio.play();
  } catch (err) {
    if (err.name !== 'AbortError') {
      console.warn('TTS playback error:', err);
    }
    updateReadButtonUI(false);
  }
}

// -----------------------------------------------------------
// 8. PHÁO HOA CONFETTI
// -----------------------------------------------------------
function triggerConfetti() {
  if (typeof confetti === 'function') {
    confetti({
      particleCount: 70,
      spread: 70,
      origin: { y: 0.6 },
      colors: ['#ef4444', '#f59e0b', '#10b981', '#3b82f6', '#ec4899']
    });
    setTimeout(() => {
      confetti({
        particleCount: 40,
        angle: 60,
        spread: 50,
        origin: { x: 0 },
        colors: ['#f59e0b', '#ef4444']
      });
      confetti({
        particleCount: 40,
        angle: 120,
        spread: 50,
        origin: { x: 1 },
        colors: ['#10b981', '#3b82f6']
      });
    }, 180);
  }
}

// -----------------------------------------------------------
// 9. BÀN PHÍM TẮT (A, B, C, D)
// -----------------------------------------------------------
function initKeyboardNav() {
  document.addEventListener('keydown', (e) => {
    const key = e.key.toUpperCase();
    const quizScreen = document.getElementById('screen-quiz');
    if (quizScreen && quizScreen.classList.contains('active')) {
      if (['A', 'B', 'C', 'D'].includes(key)) {
        const btn = document.querySelector(`.quiz-opt-btn[data-key="${key}"]:not(:disabled)`);
        if (btn) btn.click();
      }
    }
  });
}

function escapeHtml(str) {
  if (!str) return '';
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}


// -----------------------------------------------------------
// 10. CHỌN MODE & PHẦN DÙNG CHUNG CỦA MODE CHỌN SỐ / VÒNG QUAY
// -----------------------------------------------------------
// Tăng mỗi khi vào hoặc rời một ván, để kết quả của ván cũ không hiện nhầm.
let roundId = 0;

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

function formatMoney(amount) {
  if (amount >= 1000000 && amount % 100000 === 0) {
    return `${(amount / 1000000).toLocaleString('vi-VN')} triệu`;
  }
  if (amount >= 1000 && amount % 1000 === 0) return `${(amount / 1000).toLocaleString('vi-VN')}k`;
  return `${amount.toLocaleString('vi-VN')}đ`;
}

function addReward(amount) {
  state.totalLixi += amount;
  localStorage.setItem('lixi_balance', state.totalLixi);
  updateBalanceDisplay();
}

async function postGame(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    cache: 'no-store',
    body: JSON.stringify(body || {})
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    const err = new Error(typeof data.detail === 'string' ? data.detail : 'Chưa nhận được kết quả, bạn thử lại nhé!');
    err.status = res.status;
    throw err;
  }
  return res.json();
}

async function refreshConfig() {
  try {
    const res = await fetch('/api/lixi/config', { cache: 'no-store' });
    if (res.ok) state.config = await res.json();
  } catch (e) {
    console.warn('Không tải được cấu hình mới, dùng cấu hình hiện có:', e);
  }
  document.querySelectorAll('.mode-card').forEach(card => {
    card.hidden = !state.config[card.dataset.mode].enabled;
  });
}

async function openMode(mode) {
  playSound('click');
  const round = ++roundId;
  await refreshConfig();
  if (round !== roundId) return;
  if (!state.config[mode].enabled) {
    alert('Trò chơi này vừa được tắt, bạn chọn trò khác nhé!');
    return;
  }
  state.mode = mode;
  if (mode === 'quiz') {
    showScreen('screen-age');
  } else if (mode === 'number') {
    openNumberScreen();
    showScreen('screen-number');
  } else {
    resetWheel();
    showScreen('screen-wheel');
  }
}

function returnToModeScreen() {
  playSound('click');
  roundId++;
  stopReadQuiz();
  state.currentQuestion = null;
  showScreen('screen-mode');
}

function playAgain() {
  if (state.mode === 'quiz') returnToAgeScreen();
  else openMode(state.mode);
}

function showPrize(amount) {
  const won = amount > 0;
  document.getElementById('congrat-icon-box').innerHTML = `
    <div class="lixi-coin-badge">${won ? '🧧' : '🍀'}</div>
    <div class="lixi-tag-name">${won ? 'LÌ XÌ' : 'MAY MẮN'}</div>
  `;
  const titleEl = document.getElementById('congrat-title-text');
  titleEl.textContent = won ? '🎉 CHÚC MỪNG BẠN!' : 'CHÚC BẠN MAY MẮN LẦN SAU!';
  titleEl.style.color = won ? '#dc2626' : '#e11d48';
  document.getElementById('congrat-prize-text').textContent = `${formatMoney(amount)} Lì Xì`;
  document.getElementById('congrat-detail-text').hidden = true;
  document.getElementById('btn-play-again').textContent = 'Quay Tiếp 🎡';
  showScreen('screen-congrat');
}

function celebrate(amount) {
  addReward(amount);
  playSound(amount > 0 ? 'correct' : 'wrong');
  if (amount > 0) triggerConfetti();
}

// -----------------------------------------------------------
// 11. MODE CHỌN SỐ
// -----------------------------------------------------------
// Bảng đang chơi: { id, count, opened: { số: tiền } }. Giữ lại khi rời màn hoặc tải lại trang.
const BOARD_KEY = 'lixi_number_board';
let numberBoard = null;
try {
  numberBoard = JSON.parse(localStorage.getItem(BOARD_KEY));
} catch (e) {
  console.warn('Không đọc được bảng số cũ:', e);
}

function saveNumberBoard() {
  localStorage.setItem(BOARD_KEY, JSON.stringify(numberBoard));
}

function newNumberBoard() {
  roundId++;
  numberBoard = { id: null, count: state.config.number.count, opened: {} };
  saveNumberBoard();
  renderNumberBoard();
}

function openNumberScreen() {
  if (!numberBoard || numberBoard.count !== state.config.number.count) newNumberBoard();
  else renderNumberBoard();
}

function renderNumberBoard() {
  const grid = document.getElementById('number-grid');
  grid.innerHTML = '';
  for (let n = 1; n <= numberBoard.count; n++) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'number-card';
    btn.dataset.number = n;
    btn.textContent = n;
    btn.setAttribute('aria-label', `Số ${n}`);
    btn.addEventListener('click', () => pickNumber(n));
    grid.appendChild(btn);
    if (n in numberBoard.opened) openNumberCard(btn, n, numberBoard.opened[n]);
  }
  setNumberBusy(false);
  document.getElementById('number-status').textContent = closedNumberCards().length
    ? 'Mỗi bao giấu một số tiền, chọn số mấy?'
    : 'Đã mở hết các bao!';
}

function closedNumberCards() {
  return [...document.querySelectorAll('.number-card:not(.is-open)')];
}

function setNumberBusy(busy) {
  document.querySelectorAll('.number-card').forEach(b => {
    b.disabled = busy || b.classList.contains('is-open');
  });
  document.getElementById('btn-random-number').disabled = busy || !closedNumberCards().length;
  const allOpen = !closedNumberCards().length;
  const openAllBtn = document.getElementById('btn-open-all');
  openAllBtn.disabled = busy;
  openAllBtn.hidden = allOpen;
  document.getElementById('btn-reset-board').hidden = !allOpen;
}

function openNumberCard(card, number, amount) {
  card.innerHTML = `<small>Số ${number}</small>${formatMoney(amount)}`;
  card.setAttribute('aria-label', `Số ${number}: ${formatMoney(amount)}`);
  card.classList.add('is-open');
}

async function handleNumberError(err, round) {
  if (err.status === 409) { // bảng hết hạn hoặc admin vừa đổi cấu hình
    await refreshConfig();
    if (round !== roundId) return;
    newNumberBoard();
  } else {
    setNumberBusy(false);
  }
  document.getElementById('number-status').textContent = err.message;
}

/** Lật các bao còn lại để xem, không cộng vào tiền đã nhận. */
async function openAllNumbers() {
  const round = ++roundId;
  playSound('click');
  setNumberBusy(true);
  try {
    const result = await postGame('/api/lixi/number/open-all', { board_id: numberBoard.id });
    if (round !== roundId) return;
    numberBoard.id = result.board_id;
    result.amounts.forEach((amount, i) => { numberBoard.opened[i + 1] = amount; });
    saveNumberBoard();
    closedNumberCards().forEach(card => {
      const n = Number(card.dataset.number);
      openNumberCard(card, n, numberBoard.opened[n]);
    });
    setNumberBusy(false);
    document.getElementById('number-status').textContent = 'Đã mở hết các bao!';
  } catch (err) {
    if (round === roundId) await handleNumberError(err, round);
  }
}

async function pickNumber(number) {
  const round = ++roundId;
  const statusEl = document.getElementById('number-status');
  const picked = document.querySelector(`.number-card[data-number="${number}"]`);
  playSound('click');
  setNumberBusy(true);
  document.querySelectorAll('.number-card.is-picked').forEach(c => c.classList.remove('is-picked'));
  picked.classList.add('is-picked');
  statusEl.textContent = `Đang mở bao số ${number}...`;

  let result;
  try {
    [result] = await Promise.all([
      postGame('/api/lixi/number/pick', { number, board_id: numberBoard.id }), wait(900)]);
  } catch (err) {
    if (round !== roundId) return;
    picked.classList.remove('is-picked');
    await handleNumberError(err, round);
    return;
  }
  if (round !== roundId) return;

  numberBoard.id = result.board_id;
  numberBoard.opened[number] = result.amount;
  saveNumberBoard();
  openNumberCard(picked, number, result.amount);
  celebrate(result.amount);
  setNumberBusy(false);
  statusEl.textContent = `Số ${number} có ${formatMoney(result.amount)}!`
    + (closedNumberCards().length ? '' : ' Đã mở hết các bao.');
}

async function pickRandomNumber() {
  const cards = closedNumberCards();
  if (!cards.length) return;
  const round = ++roundId;
  setNumberBusy(true);
  let index = Math.floor(Math.random() * cards.length);
  // Đèn chạy qua các bao chưa mở rồi chậm dần
  for (let i = 0; i < 14 && cards.length > 1; i++) {
    cards[index].classList.remove('is-hover');
    let next = Math.floor(Math.random() * (cards.length - 1));
    if (next >= index) next++;
    index = next;
    cards[index].classList.add('is-hover');
    playSound('tick');
    await wait(60 + i * 12);
    if (round !== roundId) return;
  }
  cards[index].classList.remove('is-hover');
  pickNumber(Number(cards[index].dataset.number));
}

// -----------------------------------------------------------
// 12. MODE VÒNG QUAY: VUỐT (MOBILE) HOẶC GIỮ NÚT (MÁY TÍNH)
// -----------------------------------------------------------
const WHEEL_COLORS = [
  ['#dc2626', '#ffffff'], ['#fde68a', '#7c2d12'], ['#0369a1', '#ffffff'], ['#fecdd3', '#881337'],
  ['#047857', '#ffffff'], ['#fed7aa', '#7c2d12'], ['#6d28d9', '#ffffff'], ['#bae6fd', '#0c4a6e'],
];
const MIN_SPEED = 360;    // độ/giây khi quay nhẹ nhất
const MAX_SPEED = 1800;   // độ/giây khi quay mạnh nhất
const MIN_SWIPE = 120;    // vuốt chậm hơn mức này thì chưa tính là quay
const MIN_SPIN_SECONDS = 2.8;

const wheel = { angle: 0, segments: [], busy: false, drag: null, holdStart: null };

function hasFinePointer() {
  return window.matchMedia('(hover: hover) and (pointer: fine)').matches;
}

function setWheelAngle(angle) {
  const step = 360 / wheel.segments.length;
  if (wheel.busy && Math.floor(angle / step) !== Math.floor(wheel.angle / step)) tickPointer();
  wheel.angle = angle;
  document.getElementById('wheel-disc').style.transform = `rotate(${angle}deg)`;
}

let lastTick = 0;
function tickPointer() {
  const now = performance.now();
  if (now - lastTick < 45) return;
  lastTick = now;
  playSound('tick');
  document.getElementById('wheel-pointer').animate(
    [{ transform: 'rotate(-14deg)' }, { transform: 'rotate(0deg)' }], { duration: 90 });
}

function drawWheel(segments) {
  wheel.segments = segments;
  const step = 360 / segments.length;
  const point = (deg, r) => {
    const rad = (deg - 90) * Math.PI / 180;
    return `${(r * Math.cos(rad)).toFixed(3)} ${(r * Math.sin(rad)).toFixed(3)}`;
  };
  const fontSize = segments.length > 12 ? 7 : segments.length > 8 ? 8.5 : 10.5;
  const parts = segments.map((amount, i) => {
    // Ô cuối không được trùng màu với ô đầu
    const clash = i === segments.length - 1 && i % WHEEL_COLORS.length === 0;
    const [bg, fg] = WHEEL_COLORS[clash ? 3 : i % WHEEL_COLORS.length];
    const mid = (i + 0.5) * step;
    return `
      <path d="M0 0 L${point(i * step, 98)} A98 98 0 0 1 ${point((i + 1) * step, 98)} Z"
        fill="${bg}" stroke="#fffbeb" stroke-width="1.2"/>
      <text transform="rotate(${mid - 90}) translate(90 0)" text-anchor="end" dominant-baseline="central"
        font-size="${fontSize}" fill="${fg}">${amount > 0 ? formatMoney(amount) : 'Hụt rồi'}</text>`;
  });
  document.getElementById('wheel-disc').innerHTML =
    `<svg viewBox="-100 -100 200 200" role="img" aria-label="Vòng quay gồm: ${segments.map(formatMoney).join(', ')}">${parts.join('')}</svg>`;
}

function setPower(power) {
  document.getElementById('power-fill').style.transform = `scaleX(${power})`;
}

function setWheelBusy(busy) {
  wheel.busy = busy;
  document.getElementById('btn-hold-spin').disabled = busy;
  document.getElementById('wheel-disc').classList.toggle('is-busy', busy);
}

function resetWheel() {
  wheel.drag = null;
  wheel.holdStart = null;
  setWheelBusy(false);
  setPower(0);
  drawWheel(state.config.wheel.segments);
  setWheelAngle(wheel.angle % 360);
  document.getElementById('wheel-status').textContent = hasFinePointer()
    ? 'Giữ nút càng lâu, vòng quay càng mạnh.'
    : 'Vuốt càng mạnh, quay càng lâu.';
}

/** Chạy onFrame mỗi khung hình tới khi nó trả về true hoặc ván bị huỷ. */
function animateRound(round, onFrame) {
  return new Promise(resolve => {
    const start = performance.now();
    const frame = now => {
      if (round !== roundId) return resolve(false);
      if (onFrame(Math.max(0, now - start) / 1000)) return resolve(true);
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  });
}

/** Giảm tốc mượt từ vận tốc speed và đi đúng quãng distance (độ). */
function decelerate(round, direction, speed, distance) {
  const from = wheel.angle;
  const duration = 3 * distance / speed; // ease-out bậc 3 có vận tốc đầu = 3 * quãng / thời gian
  return animateRound(round, t => {
    const p = Math.min(1, t / duration);
    setWheelAngle(from + direction * distance * (1 - Math.pow(1 - p, 3)));
    return p === 1;
  });
}

async function spinWheel(power, direction) {
  if (wheel.busy) return;
  const round = ++roundId;
  const statusEl = document.getElementById('wheel-status');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reducedMotion) power = 0;
  const speed = MIN_SPEED + power * (MAX_SPEED - MIN_SPEED);
  setPower(power);
  setWheelBusy(true);
  statusEl.textContent = `Đang quay với ${Math.max(1, Math.round(power * 100))}% lực...`;

  // Quay đều trong lúc chờ server trả kết quả
  let result = null;
  let error = null;
  postGame('/api/lixi/wheel/spin').then(r => { result = r; }, e => { error = e; });
  const from = wheel.angle;
  const alive = await animateRound(round, t => {
    setWheelAngle(from + direction * speed * t);
    return result || error;
  });
  if (!alive) return;

  if (error) {
    if (!await decelerate(round, direction, speed, 360)) return;
    await refreshConfig();
    if (round !== roundId) return;
    resetWheel();
    statusEl.textContent = error.message;
    return;
  }

  // Admin vừa đổi cấu hình: vẽ lại để kim chỉ đúng ô
  if (JSON.stringify(result.segments) !== JSON.stringify(wheel.segments)) drawWheel(result.segments);

  const step = 360 / result.segments.length;
  const jitter = (Math.random() - 0.5) * 0.7 * step; // không dừng sát vạch
  const targetAngle = -((result.index + 0.5) * step + jitter);
  const mod = a => ((a % 360) + 360) % 360;
  const toTarget = mod(direction * (targetAngle - wheel.angle));
  const maxSeconds = Math.max(MIN_SPIN_SECONDS, state.config.wheel.max_spin_seconds);
  const seconds = MIN_SPIN_SECONDS + power * (maxSeconds - MIN_SPIN_SECONDS);
  const turns = Math.max(toTarget < 240 ? 1 : 0, Math.round((speed * seconds / 3 - toTarget) / 360));
  if (!await decelerate(round, direction, speed, toTarget + turns * 360)) return;

  statusEl.textContent = result.amount > 0 ? `Trúng ${formatMoney(result.amount)}!` : 'Hụt mất rồi!';
  celebrate(result.amount);
  await wait(1300);
  if (round !== roundId) return;
  showPrize(result.amount);
}

function initWheel() {
  const disc = document.getElementById('wheel-disc');
  const button = document.getElementById('btn-hold-spin');
  const statusEl = document.getElementById('wheel-status');

  // --- Vuốt / kéo trực tiếp vòng quay ---
  const pointerAngle = e => {
    const r = disc.parentElement.getBoundingClientRect();
    return Math.atan2(e.clientY - r.top - r.height / 2, e.clientX - r.left - r.width / 2) * 180 / Math.PI;
  };
  disc.addEventListener('pointerdown', e => {
    if (wheel.busy || wheel.drag || wheel.holdStart !== null || e.button !== 0) return;
    getAudioContext();
    disc.setPointerCapture(e.pointerId);
    wheel.drag = { id: e.pointerId, last: pointerAngle(e), samples: [{ t: e.timeStamp, a: wheel.angle }] };
  });
  disc.addEventListener('pointermove', e => {
    const drag = wheel.drag;
    if (!drag || drag.id !== e.pointerId) return;
    const current = pointerAngle(e);
    const delta = ((current - drag.last + 540) % 360) - 180; // qua mốc ±180° không bị nhảy
    drag.last = current;
    setWheelAngle(wheel.angle + delta);
    drag.samples.push({ t: e.timeStamp, a: wheel.angle });
    while (drag.samples.length > 2 && e.timeStamp - drag.samples[0].t > 100) drag.samples.shift();
  });
  disc.addEventListener('pointerup', e => {
    const drag = wheel.drag;
    if (!drag || drag.id !== e.pointerId) return;
    wheel.drag = null;
    const first = drag.samples[0];
    // Tính tới lúc nhấc tay: kéo rồi dừng lại mới thả thì không phải là vuốt
    const elapsed = Math.max(e.timeStamp - first.t, 8) / 1000;
    const velocity = (wheel.angle - first.a) / elapsed;
    if (Math.abs(velocity) < MIN_SWIPE) {
      statusEl.textContent = 'Nhẹ quá, vuốt mạnh hơn chút nữa nhé!';
      return;
    }
    const power = Math.min(1, Math.max(0, (Math.abs(velocity) - MIN_SPEED) / (MAX_SPEED - MIN_SPEED)));
    spinWheel(power, Math.sign(velocity));
  });
  disc.addEventListener('pointercancel', () => { wheel.drag = null; });

  // --- Giữ nút để lấy lực ---
  const holdPower = () =>
    Math.min(1, (performance.now() - wheel.holdStart) / (state.config.wheel.hold_seconds * 1000));
  const startHold = () => {
    if (wheel.busy || wheel.drag || wheel.holdStart !== null) return;
    getAudioContext();
    wheel.holdStart = performance.now();
    button.classList.add('is-holding');
    const grow = () => {
      if (wheel.holdStart === null) return;
      const power = holdPower();
      setPower(power);
      statusEl.textContent = power === 1 ? 'Đầy lực rồi, thả ra thôi!' : `Đang lấy lực: ${Math.round(power * 100)}%`;
      requestAnimationFrame(grow);
    };
    grow();
  };
  const endHold = spin => {
    if (wheel.holdStart === null) {
      button.classList.remove('is-holding');
      return;
    }
    const power = holdPower();
    wheel.holdStart = null;
    button.classList.remove('is-holding');
    if (spin) spinWheel(power, 1);
    else resetWheel();
  };
  const isHoldKey = e => e.key === ' ' || e.key === 'Enter';
  button.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    button.setPointerCapture(e.pointerId);
    startHold();
  });
  button.addEventListener('pointerup', () => endHold(true));
  button.addEventListener('pointercancel', () => endHold(false));
  button.addEventListener('contextmenu', e => e.preventDefault());
  button.addEventListener('keydown', e => {
    if (!isHoldKey(e)) return;
    e.preventDefault();
    if (!e.repeat) startHold();
  });
  button.addEventListener('keyup', e => { if (isHoldKey(e)) { e.preventDefault(); endHold(true); } });
  button.addEventListener('blur', () => endHold(false));
}
