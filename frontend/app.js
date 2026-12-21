"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const state = {token: "", principal: null, bookings: [], filter: "all", selected: null, busy: false, cooldown: 0};
  const roles = {admin: "Администратор", member: "Участник", viewer: "Наблюдатель"};
  const localDate = date => `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
  const formatDate = value => new Intl.DateTimeFormat("ru-RU", {day:"numeric", month:"short", year:"numeric"}).format(new Date(value));
  const formatHour = value => new Intl.DateTimeFormat("ru-RU", {hour:"2-digit", minute:"2-digit"}).format(new Date(value));
  const canWrite = () => state.principal && state.principal.role !== "viewer";

  function notice(text, type="success") {
    $("notice").textContent = text;
    $("notice").className = "notice" + (type === "success" ? "" : " " + type);
    $("notice").hidden = false;
  }
  function controls() {
    const wait = state.busy || Date.now() < state.cooldown;
    document.querySelectorAll('form button[type="submit"],#refresh,#check-health,#read-again,#confirm-cancel').forEach(button => {button.disabled = wait;});
    $("cancel-booking").disabled = !canWrite() || state.selected?.status !== "active" || wait;
  }
  function logout() {
    state.token = ""; state.principal = null; state.bookings = []; state.selected = null;
    $("login-form").reset(); $("user-form").reset(); $("booking-form").reset();
    $("login-panel").hidden = false; $("authenticated").hidden = true;
    $("users-nav").hidden = true; $("logout").hidden = true;
    $("identity").textContent = "Гость"; $("identity-note").textContent = "Войдите по токену"; $("avatar").textContent = "?";
    $("nav-count").textContent = "—"; $("new-token").value = "";
    $("booking-rows").replaceChildren(); $("details").replaceChildren();
    document.querySelectorAll("dialog[open]").forEach(dialog => dialog.close());
    defaultSlot(); setView("bookings"); controls();
  }
  async function api(path, method="GET", body) {
    if (state.busy) throw new Error("Дождитесь завершения текущего запроса.");
    if (Date.now() < state.cooldown) throw new Error("Лимит запросов исчерпан. Дождитесь окончания паузы внизу страницы.");
    state.busy = true; controls();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const headers = {"Accept":"application/json"};
      if (state.token) headers.Authorization = "Bearer " + state.token;
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        signal:controller.signal, cache:"no-store", credentials:"omit", redirect:"error"});
      const raw = await response.text();
      let data;
      try {data = raw ? JSON.parse(raw) : {};} catch {data = {error:raw.slice(0,200)};}
      if (path === "/health" && response.status === 503 && typeof data.postgres === "string") return {data, cache:null};
      if (!response.ok) {
        if (response.status === 429) {
          const delay = Math.min(120, Math.max(1, Number(response.headers.get("Retry-After")) || 60));
          state.cooldown = Date.now()+delay*1000;
          throw new Error("Сработал лимит WAF: не более 10 запросов в минуту. Подождите около минуты и повторите действие.");
        }
        if (response.status === 401) {
          const hadSession = !!state.principal;
          if (hadSession) logout();
          throw new Error(hadSession ? "Токен больше не действует. Войдите снова." : "Токен не принят. Проверьте, что скопировали его полностью.");
        }
        if (response.status === 409) throw new Error(data.error === "слот уже занят" ? "Этот ресурс уже забронирован на выбранное время. Выберите другой час." : (data.error || "Запись уже существует."));
        if (response.status >= 500) throw new Error("Приложение временно недоступно. Проверьте состояние системы и повторите действие.");
        throw new Error(data.error || `Запрос отклонен: HTTP ${response.status}`);
      }
      return {data, cache:response.headers.get("X-Cache")};
    } catch (error) {
      if (error.name === "AbortError") throw new Error("Ответ не получен вовремя. Перед повторным созданием обновите список: бронь могла сохраниться.");
      if (error instanceof TypeError) throw new Error("Не удалось связаться с приложением. Проверьте подключение к стенду.");
      throw error;
    } finally {clearTimeout(timer); state.busy = false; controls();}
  }
  async function action(fn) {
    try {await fn();} catch (error) {notice(error.message, "error");}
  }
  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }
  function updateBooking(booking) {
    const i = state.bookings.findIndex(item => item.id === booking.id);
    if (i >= 0) state.bookings[i] = booking;
    else state.bookings.unshift(booking);
    state.bookings = state.bookings.slice(0,50); renderBookings();
  }
  function renderBookings() {
    const items = state.bookings;
    $("active-count").textContent = String(items.filter(b => b.status === "active").length);
    $("cancelled-count").textContent = String(items.filter(b => b.status === "cancelled").length);
    $("total-count").textContent = String(items.length); $("nav-count").textContent = String(items.length);
    const term = $("search").value.trim().toLocaleLowerCase();
    const filtered = items.filter(b => (state.filter === "all" || b.status === state.filter) &&
      (!term || b.resource_id.toLocaleLowerCase().includes(term) || String(b.id).includes(term)));
    const rows = filtered.map(booking => {
      const row = node("tr");
      const resource = node("td"); resource.append(node("span","resource-title",booking.resource_id),node("span","resource-id",`Бронь № ${booking.id}`));
      const when = node("td"); when.append(node("span","time-date",formatDate(booking.slot_start)),
        node("span","time-hour",`${formatHour(booking.slot_start)} — ${formatHour(new Date(new Date(booking.slot_start).getTime()+3600000))}`));
      const status = node("td"); status.append(node("span",`badge ${booking.status === "active" ? "active" : "cancelled"}`,booking.status === "active" ? "Активна" : "Отменена"));
      const actions = node("td"); const open = node("button","row-open","Открыть ↗");
      open.setAttribute("aria-label", `Открыть бронь ${booking.id}`);
      open.addEventListener("click", () => action(() => readBooking(booking.id)));
      actions.append(open); row.append(resource,when,status,actions); return row;
    });
    $("booking-rows").replaceChildren(...rows);
    $("empty-state").hidden = filtered.length !== 0;
    $("empty-state").querySelector("h3").textContent = items.length ? "Ничего не найдено" : "Здесь появятся бронирования";
    $("empty-state").querySelector("p").textContent = items.length ? "Измените поиск или фильтр по статусу." : (canWrite() ? "Создайте первую запись с помощью формы справа." : "Доступных бронирований пока нет.");
    $("results-caption").textContent = `Показано ${filtered.length} из ${items.length} записей`;
  }
  function setView(view) {
    if (view === "users" && state.principal?.role !== "admin") return;
    const names = {bookings:"Бронирования", system:"Состояние системы", users:"Пользователи"};
    document.querySelectorAll(".view").forEach(element => {element.hidden = element.id !== `${view}-view`;});
    document.querySelectorAll("[data-view]").forEach(button => button.classList.toggle("selected",button.dataset.view === view));
    $("breadcrumb-page").textContent = names[view];
  }
  async function refreshList(showNotice=true) {
    const result = await api("/bookings");
    if (!Array.isArray(result.data.items)) throw new Error("Сервер вернул неожиданный формат списка бронирований.");
    state.bookings = result.data.items; renderBookings();
    if (showNotice) notice("Список бронирований обновлен.");
  }
  function showSession() {
    const p = state.principal;
    $("login-panel").hidden = true; $("authenticated").hidden = false;
    $("identity").textContent = roles[p.role] || p.role;
    $("identity-note").textContent = p.role === "member" ? "Свои бронирования" : "Общий доступ к записям";
    $("avatar").textContent = p.role === "admin" ? "АД" : p.role === "viewer" ? "НБ" : "УЧ";
    $("users-nav").hidden = p.role !== "admin"; $("logout").hidden = false;
    $("booking-form").hidden = !canWrite(); $("viewer-note").hidden = !!canWrite();
    $("scope-note").textContent = p.role === "member" ? "Последние 50 ваших бронирований." : "Последние 50 бронирований всех пользователей.";
    state.filter = "all"; $("search").value = "";
    document.querySelectorAll("[data-filter]").forEach(button => button.classList.toggle("selected",button.dataset.filter === "all"));
    setView("bookings"); defaultSlot(); controls();
  }
  function defaultSlot() {
    const next = new Date(Date.now()+3600000); next.setMinutes(0,0,0);
    $("day").min = localDate(new Date()); $("day").value = localDate(next); $("hour").value = String(next.getHours()); slotSummary();
  }
  function slotSummary() {
    if (!$("day").value || $("hour").value === "") return;
    const hour = Number($("hour").value); const pad = x => String(x).padStart(2,"0");
    $("slot-summary").textContent = `${pad(hour)}:00 — ${pad((hour+1)%24)}:00 · местное время`;
  }
  async function readBooking(id) {
    const result = await api(`/bookings/${id}`); state.selected = result.data; updateBooking(result.data);
    $("detail-title").textContent = `Бронирование № ${result.data.id}`;
    const lines = [["Ресурс",result.data.resource_id],["Дата и время",`${formatDate(result.data.slot_start)}, ${formatHour(result.data.slot_start)}`],
      ["Продолжительность","1 час"],["Статус",result.data.status === "active" ? "Активна" : "Отменена"],
      ["Владелец",result.data.user_id]];
    $("details").replaceChildren(...lines.flatMap(([label,value]) => [node("dt","",label),node("dd","",value)]));
    $("cache-result").textContent = result.cache === "HIT" ? "HIT · запись прочитана из кеша Redis." : result.cache === "MISS" ? "MISS · запись прочитана из PostgreSQL и добавлена в кеш." : "Запись получена от приложения.";
    $("cancel-booking").hidden = !canWrite(); controls();
    if (!$("detail-dialog").open) $("detail-dialog").showModal();
  }

  document.querySelectorAll("[data-view]").forEach(button => button.addEventListener("click", () => setView(button.dataset.view)));
  document.querySelectorAll("[data-filter]").forEach(button => button.addEventListener("click", () => {
    state.filter = button.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach(b => b.classList.toggle("selected",b === button)); renderBookings();
  }));
  document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => $(button.dataset.close).close()));
  $("token-dialog").addEventListener("close", () => {$("new-token").value = "";});
  $("search").addEventListener("input", renderBookings);
  $("day").addEventListener("change", slotSummary); $("hour").addEventListener("change", slotSummary);
  $("refresh").addEventListener("click", () => action(refreshList));
  $("logout").addEventListener("click", () => {logout(); notice("Вы вышли из аккаунта.","info");});
  $("login-form").addEventListener("submit", event => {
    event.preventDefault(); action(async () => {
      const token = $("token").value.trim();
      if (!/^[a-fA-F0-9]{64}$/.test(token)) throw new Error("Токен должен содержать 64 шестнадцатеричных символа.");
      state.token = token;
      let result;
      try {result = await api("/session");} catch (error) {state.token = ""; throw error;}
      if (!roles[result.data.role]) {state.token = ""; throw new Error("Сервер вернул неизвестную роль.");}
      state.principal = result.data; $("token").value = ""; showSession();
      notice(`Вы вошли как ${roles[result.data.role].toLocaleLowerCase()}.`);
      await refreshList(false);
    });
  });
  $("booking-form").addEventListener("submit", event => {
    event.preventDefault(); action(async () => {
      if (!canWrite()) throw new Error("У вашей роли нет права создавать бронирования.");
      const resource = $("resource").value.trim();
      const [y,m,d] = $("day").value.split("-").map(Number);
      const slot = new Date(y,m-1,d,Number($("hour").value),0,0,0);
      if (!resource || new TextEncoder().encode(resource).length > 64) throw new Error("Название ресурса должно занимать от 1 до 64 байт.");
      if (!Number.isFinite(slot.getTime()) || slot.getTime() <= Date.now()) throw new Error("Выберите дату и время в будущем.");
      if (slot.getUTCMinutes() !== 0) throw new Error("Слот должен начинаться в начале часа по UTC. Проверьте часовой пояс компьютера.");
      const result = await api("/bookings","POST", {resource_id:resource,slot_start:slot.toISOString()});
      updateBooking(result.data); notice(`Бронирование № ${result.data.id} создано. ${resource}, ${formatDate(slot)}, ${formatHour(slot)}.`);
    });
  });
  $("read-again").addEventListener("click", () => {if (state.selected) action(() => readBooking(state.selected.id));});
  $("cancel-booking").addEventListener("click", () => {if (canWrite() && state.selected?.status === "active") $("cancel-dialog").showModal();});
  $("confirm-cancel").addEventListener("click", () => action(async () => {
    if (!canWrite() || !state.selected) return;
    const result = await api(`/bookings/${state.selected.id}`,"DELETE");
    updateBooking(result.data); state.selected = result.data;
    $("cancel-dialog").close(); $("detail-dialog").close(); notice(`Бронирование № ${result.data.id} отменено. Слот снова доступен.`);
  }));
  $("check-health").addEventListener("click", () => action(async () => {
    const result = await api("/health");
    for (const component of ["postgres","redis","rabbitmq"]) {
      const badge = document.querySelector(`[data-health="${component}"]`);
      const ok = result.data[component] === "ok";
      badge.className = "badge " + (ok ? "active" : "error"); badge.textContent = ok ? "Доступен" : "Недоступен";
    }
    $("health-time").textContent = `Проверено: ${formatHour(new Date())}. Автоматический опрос выключен.`;
    const healthy = ["postgres","redis","rabbitmq"].every(key => result.data[key] === "ok");
    notice(healthy ? "Все соединения доступны." : "Есть недоступные зависимости. Проверьте состояние стенда.",healthy ? "success" : "error");
  }));
  $("user-form").addEventListener("submit", event => {
    event.preventDefault(); action(async () => {
      if (state.principal?.role !== "admin") throw new Error("Требуется роль администратора.");
      const result = await api("/users","POST", {name:$("username").value.trim(),role:$("role").value});
      $("new-token").value = result.data.token; $("copy-token").textContent = "Скопировать токен"; $("token-dialog").showModal();
      notice(`Создан аккаунт ${result.data.name}. Роль: ${roles[result.data.role].toLocaleLowerCase()}.`);
    });
  });
  $("copy-token").addEventListener("click", () => action(async () => {
    try {await navigator.clipboard.writeText($("new-token").value); $("copy-token").textContent = "Токен скопирован ✓";}
    catch {$("new-token").focus(); $("new-token").select(); notice("Токен выделен. Скопируйте его сочетанием Ctrl+C.","info");}
  }));
  for (let h=0;h<24;h++) {const option = node("option","",`${String(h).padStart(2,"0")}:00`);option.value = String(h);$("hour").append(option);}
  $("today").textContent = new Intl.DateTimeFormat("ru-RU",{day:"numeric",month:"long",year:"numeric"}).format(new Date());
  $("timezone").textContent = Intl.DateTimeFormat().resolvedOptions().timeZone;
  defaultSlot(); controls();
  setInterval(() => {
    const seconds = Math.max(0,Math.ceil((state.cooldown-Date.now())/1000));
    $("quota-note").textContent = seconds ? `Пауза после ограничения WAF: ${seconds} с` : "Лимит: 10 запросов в минуту · без автообновления";
    controls();
  },1000);
})();
