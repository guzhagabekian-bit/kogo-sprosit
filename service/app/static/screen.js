// Экран для класса: раз в две секунды спрашиваем у сервера, не изменилось ли что-нибудь.
let before = '';
setInterval(async () => {
  try {
    const page = new DOMParser().parseFromString(await (await fetch(location.href)).text(), 'text/html');
    const wall = page.getElementById('wall').innerHTML;
    const same = wall.replace(/data-timer="[^"]*"/, '');
    if (same === before) return;
    before = same;
    document.getElementById('wall').innerHTML = wall;
    startTimers();
  } catch (error) { /* нет связи: оставляем то, что уже на экране */ }
}, 2000);
document.getElementById('full').onclick = () => document.documentElement.requestFullscreen();
