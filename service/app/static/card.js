// Карточка ученика: выбор уровня, отметка и свайп.
// Сервер прислал все задания сразу (в теге с id="data"), поэтому уровень меняется без загрузки страницы.

const data = JSON.parse(document.getElementById('data').textContent);
const card = document.getElementById('card');
const $ = id => document.getElementById(id);
let level = data.level;                              // '1', '2', '3' или 'board'
const place = { 1: 0, 2: 0, 3: 0, board: 0 };        // какое по счёту задание показываем на каждом уровне

const current = () => (data.tasks[level] || [])[place[level]];

function draw() {
  const task = current(), board = level === 'board', mark = card.elements.mark.value;
  document.querySelectorAll('[data-level]').forEach(b => {
    b.classList.toggle('on', b.dataset.level === level);
    b.disabled = b.dataset.level !== 'board' && !data.tasks[b.dataset.level].length;
  });
  $('text').textContent = task ? task.text : 'Дайте своё задание';
  $('answer').hidden = !(task && task.answer);
  $('answer').querySelector('span').textContent = task ? task.answer : '';
  $('other').hidden = (data.tasks[level] || []).length < 2;
  $('seat').hidden = board;
  $('toboard').hidden = !board;
  const failed = task ? (data.tries[task.id] || 0) + 1 : 99;
  $('pass').hidden = mark !== 'no' || failed >= data.maxTries;
  $('next').textContent = mark && !board ? 'Следующий ученик' : 'Другой ученик';
  $('next').classList.toggle('plain', !mark || board);
  card.elements.task_id.value = task ? task.id : 0;
}

// Что показать на экране для класса
function show() {
  const task = current();
  fetch(data.showUrl, { method: 'POST', body: new URLSearchParams({ student: data.student, task: task ? task.id : 0 }) });
}

document.querySelectorAll('[data-level]').forEach(b => b.onclick = () => { level = b.dataset.level; draw(); show(); });
function otherTask() {
  place[level] = (place[level] + 1) % Math.max(1, (data.tasks[level] || []).length);
  draw(); show();
}
$('other').onclick = otherTask;
card.addEventListener('marked', draw);

// Карточка улетает, потом форма уходит на сервер
let busy = false;
function send(action, x, y) {
  if (busy) return;
  busy = true;
  if (level === 'board' && action === 'next') card.elements.mark.value = '';   // у доски отметку ставят потом
  card.elements.action.value = action;
  card.style.transition = 'transform .25s ease-in, opacity .25s';
  card.style.transform = `translate(${x}px, ${y}px) rotate(${x / 25}deg)`;
  card.style.opacity = 0;
  setTimeout(() => card.submit(), 230);
}
const next = side => send('next', side * 500, 0);
function again() {                                   // ещё одно задание: с отметкой записываем ответ, без отметки меняем задание
  if (level !== 'board' && card.elements.mark.value) send('again', 0, -500);
  else { settle(); otherTask(); }
}
$('next').onclick = () => next(1);
$('again').onclick = again;
$('pass').onclick = () => send('pass', 500, 0);
$('toboard').onclick = () => send('board', 500, 0);
document.addEventListener('keydown', e => {
  if (e.key === 'ArrowRight') next(1);
  if (e.key === 'ArrowLeft') next(-1);
  if (e.key === 'ArrowUp') { e.preventDefault(); again(); }
});

// Свайп. Вбок - следующий ученик, вверх - ещё одно задание этому же ученику.
// Если карточка длиннее экрана, палец сначала прокручивает страницу, и только у нижнего края поднимает карточку.
let start = null;
const stamp = $('stamp');
const STAMPS = { ok: '✓ Верно', part: '≈ Частично', no: '✕ Нет ответа' };
function showStamp(axis, shift) {                    // что запишется, если отпустить карточку
  const mark = level === 'board' ? '' : card.elements.mark.value;   // у доски отметку ставят потом
  if (axis === 'y') stamp.textContent = mark ? `${STAMPS[mark]} · ещё задание` : 'Другое задание';
  else stamp.textContent = STAMPS[mark] || 'Другой ученик';
  stamp.className = `stamp ${mark || 'skip'} ${shift < 0 ? '' : 'left'}`;
  stamp.style.opacity = Math.min(1, Math.abs(shift) / 90);
}
function settle() {
  card.style.transition = 'transform .2s';
  card.style.transform = '';
  stamp.style.opacity = 0;
}
card.addEventListener('pointerdown', e => {
  start = { x: e.clientX, y: e.clientY, axis: '', scroll: scrollY, end: document.documentElement.scrollHeight - innerHeight };
});
card.addEventListener('pointermove', e => {
  if (!start || busy) return;
  const dx = e.clientX - start.x, dy = e.clientY - start.y;
  if (!start.axis) {
    if (Math.hypot(dx, dy) < 10) return;             // палец почти не сдвинулся: это обычное нажатие
    start.axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
    card.setPointerCapture(e.pointerId);
    card.style.transition = 'none';
  }
  start.dx = dx;
  start.up = 0;
  if (start.axis === 'x') { card.style.transform = `translate(${dx}px, 0) rotate(${dx / 25}deg)`; showStamp('x', dx); }
  else {
    const wanted = start.scroll - dy;
    if (e.pointerType !== 'mouse') scrollTo(0, wanted);
    start.up = Math.max(0, e.pointerType === 'mouse' ? -dy : wanted - Math.max(0, start.end));
    card.style.transform = `translate(0, ${-start.up}px)`;
    if (start.up > 0) showStamp('y', -start.up);
  }
});
function drop(e) {
  if (!start) return;
  const s = start;
  start = null;
  if (!s.axis) return;
  const stop = click => { click.stopPropagation(); click.preventDefault(); };   // после свайпа кнопка под пальцем не нажимается
  document.addEventListener('click', stop, true);
  setTimeout(() => document.removeEventListener('click', stop, true), 60);
  if (e.type === 'pointerup' && s.axis === 'x' && Math.abs(s.dx) > 90) next(Math.sign(s.dx));
  else if (e.type === 'pointerup' && s.axis === 'y' && s.up > 80) again();
  else settle();
}
card.addEventListener('pointerup', drop);
card.addEventListener('pointercancel', drop);

choose(card, 'grade', data.grade);
choose(card, 'mark', data.mark);
draw();
show();
