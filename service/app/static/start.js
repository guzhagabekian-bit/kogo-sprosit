// Стартовый экран: карточки разлетаются, кнопка заливает экран, открываются классы.
const begin = document.getElementById('begin');

begin.onclick = event => {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;   // человек отключил анимацию в системе
  event.preventDefault();
  if (document.body.classList.contains('leave')) return;                // второй щелчок во время перехода
  document.body.classList.add('leave');                                 // карточки разлетаются: см. .leave в style.css
  sessionStorage.setItem('fromStart', '1');

  const box = begin.getBoundingClientRect();
  const wave = document.createElement('div');
  wave.className = 'wave';
  wave.style.left = box.left + box.width / 2 + 'px';
  wave.style.top = box.top + box.height / 2 + 'px';
  document.body.append(wave);
  const size = Math.hypot(innerWidth, innerHeight) / 10;                // круг шириной 20 точек должен закрыть весь экран
  wave.animate([{ transform: 'scale(0)' }, { transform: `scale(${size})` }],
    { duration: 600, delay: 450, easing: 'cubic-bezier(.6,0,.3,1)', fill: 'both' });
  setTimeout(() => location.href = begin.href, 1050);
};

// Вернулись кнопкой «назад»: показываем экран как в начале
addEventListener('pageshow', event => event.persisted && location.reload());
