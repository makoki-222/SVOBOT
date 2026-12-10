"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  templates: [], config: null, template: null, consent: false,
  data: {}, preview: "", group: 0, view: "catalog", busy: false,
  lastActivity: Date.now(), request: null, epoch: 0,
  preparedDocument: null,
};
const LABELS = {
  full_name: "ФИО заявителя", region: "Регион", status: "Ваш статус", address: "Адрес",
  issue_date: "Дата возникновения проблемы",
  department: "Отдел ФССП", birth_date: "Дата рождения", phone: "Ваш телефон",
  ip_numbers: "Номера исполнительных производств", school_name: "Название школы",
};
const CARDS = {
  unpaid_allowance: { category: "Выплаты", description: "Если денежное довольствие не поступило или задерживается.", icon: "wallet" },
  ip_termination: { category: "Исполнительное производство", description: "Подготовка заявления в ФССП о прекращении производства.", icon: "document" },
  ip_suspension: { category: "Исполнительное производство", description: "Подготовка заявления в ФССП о приостановлении производства.", icon: "pause" },
  school_meals: { category: "Поддержка семьи", description: "Заявление в школу о льготном питании ребёнка участника СВО.", icon: "school" },
};
const ICONS = {
  wallet: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h15a1 1 0 0 1 1 1v11H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h13v3M20 11h-5v5h5M16 13.5h.1"/></svg>',
  document: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H5v20h14V7l-5-5ZM14 2v6h5M8 12h8M8 16h5"/></svg>',
  pause: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 3h14v18H5zM9 9v6M15 9v6M8 6h8"/></svg>',
  school: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m2 9 10-6 10 6-10 6L2 9ZM6 12v6c4 3 8 3 12 0v-6M22 9v8"/></svg>',
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showAlert(message = "") {
  $("page-alert").textContent = message;
  $("page-alert").hidden = !message;
}

function showView(name) {
  state.view = name;
  document.querySelectorAll(".view").forEach((view) => { view.hidden = view.id !== `${name}-view`; });
  const active = name === "catalog" || name === "consent" ? 0 : name === "form" ? 1 : 2;
  for (let index = 0; index < 3; index++) {
    const step = $(`step-${index}`);
    step.classList.toggle("active", index === active);
    step.classList.toggle("completed", index < active || name === "done");
    if (index === active) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  }
  showAlert();
  window.VeteranPlatform.updateBack(!["catalog", "done"].includes(name));
  window.scrollTo({ top: 0, behavior: "instant" });
  $("main-content").focus({ preventScroll: true });
}

function groups() {
  const fields = state.template.fields;
  const result = [];
  for (let index = 0; index < fields.length; index += 3) result.push(fields.slice(index, index + 3));
  return result;
}

function clearSensitiveData() {
  state.epoch++;
  if (state.request) state.request.abort();
  state.request = null;
  state.busy = false;
  state.data = {};
  state.preview = "";
  state.preparedDocument = null;
  state.consent = false;
  for (const id of ["form-next", "download-button"]) {
    const button = $(id);
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (button.dataset.label) button.textContent = button.dataset.label;
  }
  setFormControlsBusy(false);
  $("form-fields").replaceChildren();
  $("document-preview").textContent = "";
  $("answers-list").replaceChildren();
  $("consent-checkbox").checked = false;
  $("terms-checkbox").checked = false;
  $("consent-next").disabled = true;
}

function resetApp(message = "") {
  if (state.view !== "done") window.VeteranPlatform.cancel();
  clearSensitiveData();
  state.template = null;
  state.group = 0;
  $("completed-filename").textContent = "";
  showView("catalog");
  showAlert(message);
}

async function api(path, data, binary = false) {
  const controller = new AbortController();
  state.request = controller;
  try {
    const response = await fetch(path, {
      method: "POST", cache: "no-store", signal: controller.signal,
      credentials: "omit",
      headers: { "Content-Type": "application/json", ...window.VeteranPlatform.headers() },
      body: JSON.stringify({
        template_id: state.template.id, data, consent: state.consent,
        consent_version: state.config.consent_version,
        terms_accepted: $("terms-checkbox").checked, terms_version: state.config.terms_version,
      }),
    });
    if (!response.ok) {
      const error = await response.json();
      throw Object.assign(new Error(error.error || "Не удалось выполнить запрос."), { fields: error.fields || {} });
    }
    return binary ? response.blob() : response.json();
  } catch (error) {
    if (error.name === "AbortError" || error.fields) throw error;
    throw new Error(state.config.mode === "max"
      ? "Нет связи с приложением. Проверьте подключение к интернету и повторите попытку."
      : "Нет связи с локальным приложением. Проверьте, что окно start_miniapp.bat открыто, и повторите попытку.");
  } finally {
    if (state.request === controller) state.request = null;
  }
}

function setFormControlsBusy(busy) {
  document.querySelectorAll("#appeal-form input, #appeal-form select, #appeal-form textarea, #form-back, #review-back, #demo-fill, #answers-list button").forEach((control) => { control.disabled = busy; });
}

function setBusy(button, busy, text) {
  state.busy = busy;
  setFormControlsBusy(busy);
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = text;
    button.setAttribute("aria-busy", "true");
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.removeAttribute("aria-busy");
  }
  button.disabled = busy;
}

function renderCatalog() {
  $("template-list").replaceChildren();
  $("template-count").textContent = `${state.templates.length} вида обращений`;
  state.templates.forEach((template) => {
    const info = CARDS[template.id] || { category: template.organization, description: "Подготовка черновика обращения.", icon: "document" };
    const card = element("button", undefined, "template-card");
    card.type = "button";
    card.dataset.templateId = template.id;
    const top = element("span", undefined, "template-top");
    const icon = element("span", undefined, "template-icon");
    icon.innerHTML = ICONS[info.icon];
    top.append(icon, element("span", "↗", "template-arrow"));
    card.append(top, element("span", info.category, "category"), element("h3", template.title), element("p", info.description, "card-description"));
    const meta = element("span", undefined, "template-meta");
    const organization = template.organization.startsWith("Федеральная") ? "ФССП" : template.organization;
    meta.append(element("span", organization), element("span", "", "meta-dot"), element("span", `${template.fields.length} вопросов`));
    card.append(meta);
    card.addEventListener("click", () => selectTemplate(template));
    $("template-list").append(card);
  });
}

function selectTemplate(template) {
  clearSensitiveData();
  state.template = template;
  state.group = 0;
  state.lastActivity = Date.now();
  $("consent-template").textContent = template.title;
  showView("consent");
}

function toDateInput(value) {
  const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(value || "");
  return match ? `${match[3]}-${match[2]}-${match[1]}` : "";
}

function fromDateInput(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
  return match ? `${match[3]}.${match[2]}.${match[1]}` : "";
}

function renderForm(focusField) {
  if (state.preparedDocument) window.VeteranPlatform.cancel();
  state.preparedDocument = null;
  const allGroups = groups();
  const fields = allGroups[state.group];
  $("form-title").textContent = state.template.title;
  $("form-organization").textContent = state.template.organization;
  $("form-progress-label").textContent = `Данные · шаг ${state.group + 1} из ${allGroups.length}`;
  $("form-progress").value = Math.round(((state.group + 1) / allGroups.length) * 100);
  $("form-next").textContent = state.group === allGroups.length - 1 ? "Проверить обращение →" : "Продолжить →";
  $("form-fields").replaceChildren();
  fields.forEach((field) => {
    const wide = ["long_text", "multiline_text"].includes(field.type) || field.name === "address" || fields.length === 1;
    const wrapper = element("div", undefined, `field${wide ? " wide" : ""}`);
    const id = `field-${field.name}`;
    const label = element("label", LABELS[field.name] || field.prompt);
    label.htmlFor = id;
    let input;
    if (["long_text", "multiline_text"].includes(field.type)) {
      input = element("textarea");
      input.rows = field.type === "long_text" ? 5 : 3;
    } else if (field.type === "choice") {
      input = element("select");
      const placeholder = element("option", "Выберите вариант");
      placeholder.value = "";
      placeholder.disabled = true;
      input.append(placeholder);
      field.options.forEach((option) => {
        const node = element("option", option);
        node.value = option;
        input.append(node);
      });
    } else {
      input = element("input");
      input.type = field.type === "date" ? "date" : field.type === "phone" ? "tel" : "text";
      if (field.type.startsWith("passport_")) input.inputMode = "numeric";
      if (field.type === "date") {
        const now = new Date();
        input.max = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
        input.min = "1900-01-01";
      }
    }
    input.id = id;
    input.name = field.name;
    input.required = true;
    input.autocomplete = "off";
    if (field.type !== "date" && field.type !== "choice") input.maxLength = field.max_length;
    input.value = field.type === "date" ? toDateInput(state.data[field.name]) : state.data[field.name] || "";
    input.setAttribute("aria-describedby", `${id}-hint ${id}-error`);
    const hintText = field.prompt.replace(/:\s*$/, "");
    const hint = element("p", hintText, "field-hint");
    hint.id = `${id}-hint`;
    const error = element("p", "", "field-error");
    error.id = `${id}-error`;
    error.setAttribute("aria-live", "polite");
    input.addEventListener("input", () => {
      state.data[field.name] = field.type === "date" ? fromDateInput(input.value) : input.value;
      input.removeAttribute("aria-invalid");
      error.textContent = "";
    });
    input.addEventListener("change", () => {
      state.data[field.name] = field.type === "date" ? fromDateInput(input.value) : input.value;
    });
    wrapper.append(label, input, hint, error);
    $("form-fields").append(wrapper);
  });
  showView("form");
  if (focusField) $(`field-${focusField}`)?.focus();
}

function collectCurrentFields() {
  const data = {};
  groups()[state.group].forEach((field) => {
    const input = $(`field-${field.name}`);
    data[field.name] = field.type === "date" ? fromDateInput(input.value) : input.value;
  });
  Object.assign(state.data, data);
  return data;
}

function displayErrors(error) {
  const entries = Object.entries(error.fields || {});
  if (entries.length) {
    const firstField = state.template.fields.findIndex((field) => field.name === entries[0][0]);
    if (firstField >= 0 && (state.view !== "form" || state.group !== Math.floor(firstField / 3))) {
      state.group = Math.floor(firstField / 3);
      renderForm();
    }
    entries.forEach(([name, message]) => {
      const input = $(`field-${name}`);
      if (input) {
        input.setAttribute("aria-invalid", "true");
        $(`field-${name}-error`).textContent = message;
      }
    });
    $(`field-${entries[0][0]}`)?.focus();
  }
  showAlert(error.message);
}

async function submitForm(event) {
  event.preventDefault();
  if (state.busy) return;
  const epoch = state.epoch;
  const button = $("form-next");
  const data = collectCurrentFields();
  setBusy(button, true, "Проверяем…");
  showAlert();
  try {
    const result = await api("/api/validate", data);
    if (epoch !== state.epoch) return;
    Object.assign(state.data, result.data);
    if (state.group < groups().length - 1) {
      state.group++;
      setBusy(button, false);
      renderForm();
    } else {
      const preview = await api("/api/preview", state.data);
      if (epoch !== state.epoch) return;
      Object.assign(state.data, preview.data);
      state.preview = preview.preview;
      renderReview();
    }
  } catch (error) {
    if (epoch === state.epoch && error.name !== "AbortError") {
      setBusy(button, false);
      displayErrors(error);
    }
  } finally {
    if (epoch === state.epoch && state.busy) setBusy(button, false);
  }
}

function renderReview() {
  $("download-button").textContent = state.config.mode === "max" ? "Подготовить Word" : "Скачать Word";
  $("answers-list").replaceChildren();
  state.template.fields.forEach((field, index) => {
    const row = element("div", undefined, "answer-row");
    const edit = element("button", "Изменить", "text-button");
    edit.type = "button";
    edit.setAttribute("aria-label", `Изменить: ${LABELS[field.name] || field.prompt}`);
    edit.addEventListener("click", () => {
      if (state.busy) return;
      state.group = Math.floor(index / 3);
      renderForm(field.name);
    });
    row.append(element("dt", LABELS[field.name] || field.prompt), element("dd", state.data[field.name]), edit);
    $("answers-list").append(row);
  });
  $("answers-details").open = false;
  $("document-preview").textContent = state.preview;
  $("submission-info").textContent = state.template.submission_info;
  showView("review");
}

async function downloadDocument() {
  if (state.busy) return;
  const epoch = state.epoch;
  const button = $("download-button");
  setBusy(button, true, "Готовим Word…");
  showAlert();
  try {
    if (state.config.mode === "max") {
      if (!state.preparedDocument || state.preparedDocument.expiresAt <= Date.now()) {
        const document = await api("/api/document", state.data);
        if (epoch !== state.epoch) return;
        state.preparedDocument = { ...document, expiresAt: Date.now() + (document.expires_in - 2) * 1000 };
        setBusy(button, false);
        button.textContent = "Скачать Word";
        showAlert("Документ готов. Нажмите «Скачать Word», чтобы сохранить его через MAX. Ссылка действует две минуты.");
        return;
      }
      const document = state.preparedDocument;
      const result = await window.VeteranPlatform.download(document);
      if (epoch !== state.epoch) return;
      if (result?.status === "cancelled") {
        showAlert("Скачивание отменено. Ответы сохранены в форме — можно повторить попытку.");
        return;
      }
      if (result?.status !== "downloading") throw new Error("MAX не подтвердил начало скачивания. Повторите попытку.");
      setBusy(button, false);
      clearSensitiveData();
      $("completed-filename").textContent = document.filename;
      showView("done");
      return;
    }
    const blob = await api("/api/document", state.data, true);
    if (epoch !== state.epoch) return;
    const name = `${state.template.title}.docx`;
    const url = URL.createObjectURL(blob);
    const link = element("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
    setBusy(button, false);
    clearSensitiveData();
    $("completed-filename").textContent = name;
    showView("done");
  } catch (error) {
    if (epoch === state.epoch && error.name !== "AbortError") {
      displayErrors(error instanceof Error ? error : new Error("MAX не смог начать скачивание. Повторите попытку или обновите мессенджер."));
    }
  } finally {
    if (epoch === state.epoch) setBusy(button, false);
  }
}

function fillDemo() {
  const values = {
    full_name: "Иванова Ивана Ивановича",
    region: state.template.id.startsWith("ip_") ? "Алтайскому краю" : "Алтайского края",
    status: "Участник СВО", address: "656000, г. Барнаул, ул. Примерная, д. 10",
    issue_date: "15.03.2025", birth_date: "15.03.1990", phone: "+7 900 123-45-67",
    department: "Центрального районного", ip_numbers: "12345/25/22001-ИП",
    school_name: "МБОУ «Примерная школа № 1»",
  };
  state.template.fields.forEach((field) => { state.data[field.name] = values[field.name] || "Тестовое значение"; });
  renderForm();
  showAlert("Форма заполнена вымышленными данными. Можно изменить любое поле и пройти все шаги.");
}

function openLegal(kind) {
  if (!state.config) return;
  $("privacy-title").textContent = {policy:"Политика обработки данных", terms:"Условия использования", consent:"Отдельное подтверждение тестирования"}[kind];
  $("privacy-text").textContent = state.config[kind];
  $("privacy-dialog").showModal();
}
function openPrivacy() { openLegal("policy"); }
$("privacy-link").addEventListener("click", openPrivacy);
$("consent-details").addEventListener("click", openPrivacy);
$("terms-details").addEventListener("click", () => openLegal("terms"));
$("confirmation-details").addEventListener("click", () => openLegal("consent"));
$("footer-privacy").addEventListener("click", openPrivacy);
$("footer-terms").addEventListener("click", () => openLegal("terms"));
$("footer-confirmation").addEventListener("click", () => openLegal("consent"));
$("privacy-close").addEventListener("click", () => $("privacy-dialog").close());
$("privacy-ok").addEventListener("click", () => $("privacy-dialog").close());
for (const id of ["terms-checkbox", "consent-checkbox"]) $(id).addEventListener("change", () => {
  $("consent-next").disabled = !$("consent-checkbox").checked || !$("terms-checkbox").checked;
});
$("consent-back").addEventListener("click", () => resetApp());
$("consent-next").addEventListener("click", () => {
  if (!$("consent-checkbox").checked || !$("terms-checkbox").checked) return;
  state.consent = true;
  renderForm();
});
$("appeal-form").addEventListener("submit", submitForm);
$("form-back").addEventListener("click", () => {
  if (state.busy) return;
  collectCurrentFields();
  if (state.group > 0) { state.group--; renderForm(); }
  else showView("consent");
});
$("review-back").addEventListener("click", () => { if (!state.busy) renderForm(); });
$("demo-fill").addEventListener("click", () => { if (!state.busy) fillDemo(); });
$("download-button").addEventListener("click", downloadDocument);
$("new-appeal").addEventListener("click", () => resetApp());
document.querySelector(".brand").addEventListener("click", (event) => {
  event.preventDefault();
  if (state.template && state.view !== "done") $("cancel-dialog").showModal();
  else resetApp();
});
for (const id of ["cancel-form", "cancel-review"]) $(id).addEventListener("click", () => $("cancel-dialog").showModal());
$("cancel-stay").addEventListener("click", () => $("cancel-dialog").close());
$("cancel-confirm").addEventListener("click", () => {
  $("cancel-dialog").close();
  resetApp("Заполнение отменено. Ответы очищены.");
});
for (const event of ["input", "pointerdown", "keydown"]) document.addEventListener(event, () => { state.lastActivity = Date.now(); }, { passive: true });
setInterval(() => {
  if (state.template && state.view !== "done" && Date.now() - state.lastActivity >= 3600000) {
    $("cancel-dialog").close();
    $("privacy-dialog").close();
    resetApp("После часа бездействия ответы очищены. Выберите обращение, чтобы начать заново.");
  }
}, 30000);
// A native download may hide the page before MAX retrieves the file. Keep its
// short-lived ticket available; explicit cancellation still revokes it.
window.addEventListener("pagehide", clearSensitiveData);

function platformBack() {
  if ($("privacy-dialog").open) { $("privacy-dialog").close(); return; }
  if ($("cancel-dialog").open) { $("cancel-dialog").close(); return; }
  if (state.busy) return;
  if (state.view === "form") $("form-back").click();
  else if (state.view === "review") $("review-back").click();
  else if (state.view === "consent") $("consent-back").click();
}

function applyMode(config) {
  if (config.mode !== "max") return;
  $("mode-label").textContent = "MAX · тест";
  $("footer-mode").textContent = "Тестовая версия MAX";
  $("consent-title").textContent = "Проверим приложение на примере.";
  $("consent-intro").textContent = "Используйте только вымышленные сведения. Ответы передаются серверу приложения для подготовки документа.";
  $("consent-heading").textContent = "Как работает тестовая версия";
  $("consent-points").replaceChildren(...[
    "Вход подтверждается данными запуска из MAX.",
    "Ответы не записываются приложением в базу или журнал.",
    "Word доступен по секретной ссылке не более двух минут.",
  ].map((text) => element("li", text)));
  $("consent-label").textContent = "Подтверждаю по отдельным условиям тестирования, что использую только вымышленные сведения.";
  $("done-description").textContent = "MAX подтвердил начало скачивания Word. Проверьте сохранённый файл и при необходимости отредактируйте его.";
  $("done-note").textContent = "Ответы очищены из формы. Ссылка на сервере истечёт не позднее чем через две минуты после подготовки. Скачанный файл остаётся на вашем устройстве.";
}

async function init() {
  try {
    const response = await fetch("/api/config", { cache: "no-store", credentials: "omit" });
    if (!response.ok) throw new Error("Не удалось загрузить настройки приложения.");
    const config = await response.json();
    state.config = config;
    applyMode(config);
    await window.VeteranPlatform.connect(config, platformBack);
    const templatesResponse = await fetch("/api/templates", { cache: "no-store", credentials: "omit", headers: window.VeteranPlatform.headers() });
    if (!templatesResponse.ok) throw new Error("Не удалось загрузить обращения. Откройте приложение заново.");
    const data = await templatesResponse.json();
    state.templates = data.templates;
    $("privacy-text").textContent = config.policy;
    renderCatalog();
  } catch (error) {
    $("template-list").replaceChildren();
    $("template-count").textContent = "";
    showAlert(state.config?.mode === "max" ? error.message || "Не удалось загрузить приложение. Откройте его из MAX заново."
      : "Не удалось загрузить приложение. Запустите start_miniapp.bat и обновите страницу.");
  }
}
init();
