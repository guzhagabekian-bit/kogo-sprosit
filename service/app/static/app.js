// Общее для всех страниц: ожидание ИИ, вопрос перед удалением, прокрутка, кнопки отметки и таймер.

// Форма с data-confirm сначала спрашивает, форма с data-wait показывает «ИИ думает»
document.addEventListener('submit', event => {
  const form = event.target;
  if (form.dataset.sent) return event.preventDefault();       // второе нажатие, пока первое ещё уходит на сервер
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) return event.preventDefault();
  form.dataset.sent = 1;
  if (!form.dataset.wait) setTimeout(() => delete form.dataset.sent, 6000);   // ответа нет 6 секунд (сеть зависла): кнопку можно нажать ещё раз. Запрос к ИИ не повторяем
  if (form.dataset.wait) {
    const cover = document.createElement('div');
    cover.className = 'cover';
    cover.innerHTML = '<div><i></i><p></p></div>';
    cover.querySelector('p').textContent = form.dataset.wait;
    document.body.append(cover);
    // Запросы к ИИ идут по одному. Если ответа нет 15 секунд, говорим учителю, что надо подождать
    setTimeout(() => cover.querySelector('p').textContent = 'ИИ занят дольше обычного. Подождите, не закрывайте страницу', 15000);
  }
  sessionStorage.setItem('scroll', JSON.stringify([location.pathname, scrollY]));
});
addEventListener('pageshow', () => {                           // вернулись кнопкой «назад»: кнопки снова работают
  document.querySelectorAll('.cover').forEach(x => x.remove());
  document.querySelectorAll('form[data-sent]').forEach(form => delete form.dataset.sent);
});

// После нажатия кнопки страница открывается заново: возвращаем её на то же место
const saved = JSON.parse(sessionStorage.getItem('scroll') || 'null');
sessionStorage.removeItem('scroll');
if (saved && saved[0] === location.pathname && !document.querySelector('.error')) scrollTo(0, saved[1]);   // ошибка написана вверху: её должно быть видно

// Видно имя выбранного файла. Слишком большой файл не отправляем: хостинг его не пропустит
document.querySelectorAll('input[type=file]').forEach(input => input.onchange = () => {
  const file = input.files[0], big = file && file.size > 10 * 1024 * 1024;
  if (big) input.value = '';
  input.previousElementSibling.textContent = big ? 'Файл больше 10 МБ. Выберите файл поменьше' : file ? file.name : 'Файл не выбран';
});

// Отметка и оценка: нажали - загорелась, нажали ещё раз - погасла. Оценка появляется после отметки
function choose(form, name, value) {
  form.elements[name].value = value;
  form.querySelectorAll(`[data-choice=${name}] button`).forEach(b => b.classList.toggle('on', b.dataset.value === String(value)));
  if (name === 'mark') {
    const grades = form.querySelector('[data-choice=grade]');   // оценок может не быть: учитель их выключил
    if (grades) grades.hidden = !value;
    form.querySelectorAll('[data-needs-mark]').forEach(b => b.disabled = !value);
    form.dispatchEvent(new Event('marked'));
  }
}
document.querySelectorAll('[data-choice] button').forEach(button => button.onclick = () => {
  const form = button.closest('form'), name = button.parentElement.dataset.choice;
  choose(form, name, form.elements[name].value === button.dataset.value ? (name === 'grade' ? 0 : '') : button.dataset.value);
});
document.querySelectorAll('form.marked').forEach(form => choose(form, 'grade', form.elements.grade.value));

// Таймер круга: сервер сказал, сколько секунд осталось, дальше считаем сами
function startTimers() {
  document.querySelectorAll('[data-timer]').forEach(el => {
    const end = Date.now() + el.dataset.timer * 1000;
    const tick = () => {
      const left = 'stop' in el.dataset ? Number(el.dataset.timer) : Math.max(0, Math.round((end - Date.now()) / 1000));
      el.textContent = left ? Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0') : 'Время вышло';
      el.classList.toggle('over', !left);
      document.body.classList.toggle('time-over', !left);    // надпись целиком, «Следующий круг» становится главной кнопкой
      if (!left) document.querySelectorAll('form[data-early]').forEach(form => delete form.dataset.confirm);   // время вышло: «Следующий круг» больше не переспрашивает
    };
    tick();
    setInterval(() => el.isConnected && tick(), 1000);
  });
}
startTimers();
