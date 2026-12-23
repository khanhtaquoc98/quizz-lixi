/** Trang /admin: cấu hình mode Quizz, Chọn số và Vòng quay. */
const $ = id => document.getElementById(id);
const PASSWORD_KEY = 'lixi_admin_password';
let dirty = false;

const money = n => `${n.toLocaleString('vi-VN')}đ`;

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      'X-Admin-Password': encodeURIComponent(sessionStorage.getItem(PASSWORD_KEY) || ''),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok) return data;
  // Lỗi kiểm tra dữ liệu của FastAPI trả về dạng danh sách
  const detail = Array.isArray(data.detail)
    ? data.detail.map(d => d.msg.replace('Value error, ', '')).join('. ')
    : data.detail;
  const err = new Error(detail || `Lỗi máy chủ (${res.status})`);
  err.status = res.status;
  throw err;
}

function setStatus(text, kind = '') {
  $('save-status').textContent = text;
  $('save-status').className = kind ? `is-${kind}` : '';
}

function markDirty() {
  dirty = true;
  setStatus('Có thay đổi chưa lưu');
  updateSummaries();
}

// ---------------- Bảng mức tiền dùng chung cho Chọn số và Vòng quay ----------------
function addRow(kind, amount, second) {
  const max = kind === 'number' ? 100 : 1000;
  const min = kind === 'number' ? 1 : 0;
  const label = kind === 'number' ? 'Số bao' : 'Trọng số';
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td><input type="number" class="amount" min="0" max="100000000" step="1000" inputmode="numeric" required aria-label="Số tiền"></td>
    <td><input type="number" class="second" min="${min}" max="${max}" step="1" inputmode="numeric" required aria-label="${label}"></td>
    <td class="extra"></td>
    <td><button type="button" class="admin-remove" aria-label="Xoá dòng">×</button></td>`;
  tr.querySelector('.amount').value = amount;
  tr.querySelector('.second').value = second;
  tr.querySelector('.admin-remove').addEventListener('click', () => { tr.remove(); markDirty(); });
  $(`${kind}-rows`).appendChild(tr);
  return tr;
}

function readRows(kind) {
  return [...$(`${kind}-rows`).children].map(tr => ({
    tr,
    amount: Number(tr.querySelector('.amount').value),
    second: Number(tr.querySelector('.second').value),
  }));
}

function updateSummaries() {
  const numbers = readRows('number');
  const count = numbers.reduce((s, r) => s + r.second, 0);
  const total = numbers.reduce((s, r) => s + r.second * r.amount, 0);
  const fixed = !$('number-shuffle').checked;
  $('number-extra-head').textContent = fixed ? 'Thuộc số' : 'Tỉ lệ trúng';
  let next = 1;
  numbers.forEach(r => {
    const last = next + r.second - 1;
    r.tr.querySelector('.extra').textContent = r.second < 1 ? ''
      : fixed ? (r.second === 1 ? `${next}` : `${next} đến ${last}`)
        : percent(r.second, count);
    next = last + 1;
  });
  $('number-summary').textContent =
    `${count} bao, trung bình ${money(count ? Math.round(total / count) : 0)} mỗi lượt`;

  const segments = readRows('wheel');
  const weights = segments.reduce((s, r) => s + r.second, 0);
  segments.forEach(r => { r.tr.querySelector('.extra').textContent = percent(r.second, weights); });
  const expected = weights ? segments.reduce((s, r) => s + r.second * r.amount, 0) / weights : 0;
  $('wheel-summary').textContent = `${segments.length} ô, trung bình ${money(Math.round(expected))} mỗi lượt`;
  $('wheel-add').disabled = segments.length >= 16;
}

function percent(part, whole) {
  return whole ? `${(part / whole * 100).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%` : '0%';
}

// ---------------- Đổ cấu hình vào form và đọc ra ----------------
function fillForm(cfg) {
  $('quiz-enabled').checked = cfg.quiz.enabled;
  $('quiz-correct').value = cfg.quiz.reward_correct;
  $('quiz-wrong').value = cfg.quiz.reward_wrong;
  $('quiz-auto-read').checked = cfg.quiz.auto_read;

  $('number-enabled').checked = cfg.number.enabled;
  $('number-shuffle').checked = cfg.number.shuffle;
  $('number-rows').innerHTML = '';
  cfg.number.prizes.forEach(p => addRow('number', p.amount, p.quantity));

  $('wheel-enabled').checked = cfg.wheel.enabled;
  $('wheel-hold').value = cfg.wheel.hold_seconds;
  $('wheel-spin').value = cfg.wheel.max_spin_seconds;
  $('wheel-rows').innerHTML = '';
  cfg.wheel.segments.forEach(s => addRow('wheel', s.amount, s.weight));
  updateSummaries();
}

function readForm() {
  return {
    quiz: {
      enabled: $('quiz-enabled').checked,
      reward_correct: Number($('quiz-correct').value),
      reward_wrong: Number($('quiz-wrong').value),
      auto_read: $('quiz-auto-read').checked,
    },
    number: {
      enabled: $('number-enabled').checked,
      shuffle: $('number-shuffle').checked,
      prizes: readRows('number').map(r => ({ amount: r.amount, quantity: r.second })),
    },
    wheel: {
      enabled: $('wheel-enabled').checked,
      hold_seconds: Number($('wheel-hold').value),
      max_spin_seconds: Number($('wheel-spin').value),
      segments: readRows('wheel').map(r => ({ amount: r.amount, weight: r.second })),
    },
  };
}

/** step=1000 chỉ để bấm mũi tên cho nhanh, số lẻ như 8.888đ vẫn hợp lệ. */
function firstInvalidInput() {
  return [...$('config-form').querySelectorAll('input[type="number"]')].find(input => {
    const v = input.validity;
    const wholeNumber = !['wheel-hold', 'wheel-spin'].includes(input.id);
    return input.value === '' || v.badInput || v.rangeUnderflow || v.rangeOverflow
      || (wholeNumber && !Number.isInteger(Number(input.value)));
  });
}

// ---------------- Đăng nhập và lưu ----------------
async function openConfig() {
  fillForm(await api('/api/admin/config'));
  $('login-form').hidden = true;
  $('config-form').hidden = false;
  dirty = false;
  setStatus('');
}

function askLogin(message = '') {
  sessionStorage.removeItem(PASSWORD_KEY);
  $('login-form').hidden = false;
  $('login-error').textContent = message;
  $('password').focus();
}

$('login-form').addEventListener('submit', async e => {
  e.preventDefault();
  const button = e.target.querySelector('button');
  button.disabled = true;
  $('login-error').textContent = '';
  sessionStorage.setItem(PASSWORD_KEY, $('password').value);
  try {
    await openConfig();
    $('password').value = '';
  } catch (err) {
    askLogin(err.message);
  } finally {
    button.disabled = false;
  }
});

$('config-form').addEventListener('input', markDirty);

$('number-add').addEventListener('click', () => {
  addRow('number', 10000, 1).querySelector('.amount').select();
  markDirty();
});
$('wheel-add').addEventListener('click', () => {
  addRow('wheel', 10000, 1).querySelector('.amount').select();
  markDirty();
});

$('btn-defaults').addEventListener('click', async () => {
  try {
    fillForm(await api('/api/admin/config/defaults'));
    markDirty();
    setStatus('Đã điền giá trị mặc định, bấm Lưu để áp dụng');
  } catch (err) {
    setStatus(err.message, 'error');
  }
});

$('config-form').addEventListener('submit', async e => {
  e.preventDefault();
  const invalid = firstInvalidInput();
  if (invalid) {
    invalid.focus();
    setStatus(`Giá trị chưa hợp lệ, cần từ ${Number(invalid.min).toLocaleString('vi-VN')} đến ${Number(invalid.max).toLocaleString('vi-VN')}`, 'error');
    return;
  }
  $('btn-save').disabled = true;
  setStatus('Đang lưu...');
  try {
    fillForm(await api('/api/admin/config', { method: 'PUT', body: JSON.stringify(readForm()) }));
    dirty = false;
    setStatus('Đã lưu', 'ok');
  } catch (err) {
    setStatus(err.message, 'error');
    if (err.status === 401) askLogin(err.message);
  } finally {
    $('btn-save').disabled = false;
  }
});

window.addEventListener('beforeunload', e => { if (dirty) e.preventDefault(); });

if (sessionStorage.getItem(PASSWORD_KEY)) openConfig().catch(err => askLogin(err.message));
