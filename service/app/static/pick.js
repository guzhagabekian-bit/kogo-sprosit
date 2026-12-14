// «Выбрать самому»: поиск и галочки. Отмеченные идут в том порядке, в каком их отметили.
const form = document.getElementById('pick');
const order = [];

document.getElementById('find').oninput = e => {
  const text = e.target.value.trim().toLowerCase();
  document.querySelectorAll('[data-name]').forEach(row => row.hidden = !row.dataset.name.includes(text));
};

document.querySelectorAll('#pick [type=checkbox]').forEach(box => box.onchange = () => {
  if (box.checked) order.push(box.value);
  else order.splice(order.indexOf(box.value), 1);
  form.querySelector('.dock').hidden = !order.length;
});

document.getElementById('asked').onclick = () => order.forEach(id => {
  const input = document.createElement('input');
  Object.assign(input, { type: 'hidden', name: 'student', value: id });
  form.append(input);
});
