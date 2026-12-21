/* Global State */
let appState = null;
let setupDraftDays = [];
let pickerContext = null;
let pickerRawData = null;
let pickerSwapMode = "all"; // 'all' | 'free' | 'swap'
let currentAuthRole = "guest";
let featureFlags = {};
let csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
let currentDoctorData = null;
let deferredInstallPrompt = null;
let swRegistration = null;
let doctorNotifPollTimer = null;
let lastSeenDoctorNotifId = 0;
const SAVED_DOCTOR_CODE_KEY = "uob_saved_doctor_code";

const FEATURE_CATALOG = [
  { key: "feat_splash_intro", icon: "✨", title: "حدث شعار ATHENA CODE عند التحديث والدخول", desc: "تفعيل تأثير التوهج والومضة الذهبية على شعار الفريق عند فتح أو تحديث الصفحة." },
  { key: "feat_auto_distribute", icon: "⚡", title: "التوزيع التلقائي الذكي", desc: "تفعيل زر وخوارزمية التوزيع التلقائي للمدراء والمراقبين على القاعات." },
  { key: "feat_draft_mode", icon: "✏️", title: "وضع المسودة والتراجع (Undo)", desc: "إظهار شريط المسودة مع أزرار الحفظ والتراجع وإلغاء المسودة والرجوع للأصلي." },
  { key: "feat_hall_swap", icon: "⇄", title: "التبادل بين قاعتين", desc: "السماح بتبديل مراقب من قاعة إلى أخرى مع مراقب مكلّف في نفس اليوم." },
  { key: "feat_committee_deduction", icon: "🛡️", title: "خصم اللجنة الامتحانية والعلمية", desc: "تطبيق خصم المراقبات تلقائياً لأعضاء اللجان وإظهار تبويب اللجان." },
  { key: "feat_doctor_portal", icon: "🔑", title: "بوابة التدريسي وأكواد الدخول", desc: "تفعيل توليد أكواد الدخول (UOB-XXXX) والسماح للتدريسيين بتسجيل الدخول." },
  { key: "feat_viber_reminder", icon: "📱", title: "إرسال تذكير Viber", desc: "إظهار زر توليد ونسخ رسائل التذكير المخصصة عبر فايبر." },
  { key: "feat_excel_export", icon: "📊", title: "تصدير ملفات Excel (.xlsx)", desc: "تفعيل تصدير المصفوفة الشاملة وكشف الحصص كملف إكسل." },
  { key: "feat_excel_import", icon: "📥", title: "استيراد التدريسيين من Excel", desc: "السماح برفع ملف Excel (.xlsx) لإضافة التدريسيين دفعة واحدة." },
  { key: "feat_print_pdf", icon: "🖨️", title: "الطباعة / PDF", desc: "إظهار زر الطباعة الرسمية وإصدار نسخة PDF." },
  { key: "feat_unused_hall_toggle", icon: "🚫", title: "خيار «قاعة غير مستخدمة»", desc: "إظهار زر تعطيل القاعة في يوم معين داخل مربعات المصفوفة." },
  { key: "feat_kpi_cards", icon: "📈", title: "بطاقات الإحصائيات العليا", desc: "إظهار البطاقات الست (نسبة الاكتمال، الموزعين، الشواغر، القاعات...)." },
  { key: "feat_rank_summary", icon: "🎓", title: "ملخص الحصص حسب اللقب العلمي", desc: "إظهار شريط توزيع الحصص (أ.د.، أ.م.د.، د.، م.م.) أسفل المصفوفة." },
  { key: "feat_audit_log", icon: "🕒", title: "سجل التعديلات (Audit Log)", desc: "إظهار تبويب سجل التعديلات وجرس الإشعارات في الشريط العلوي." },
  { key: "feat_semester_selector", icon: "📆", title: "محدد الفصل الدراسي", desc: "إظهار قائمة اختيار الفصل الدراسي في الشريط العلوي." },
  { key: "feat_backup_restore", icon: "💾", title: "النسخ الاحتياطي والاستعادة", desc: "تفعيل تحميل واستعادة نسخة احتياطية لقاعدة البيانات (.db)." },
  { key: "feat_guided_tour", icon: "❓", title: "الشروحات التفاعلية لأول دخول", desc: "عرض جولة تعريفية تشرح جميع أجزاء واجهة الأدمن والتدريسي عند أول تسجيل دخول." },
];

function isFeatOn(key) {
  if (!featureFlags || !(key in featureFlags)) return true;
  return Boolean(featureFlags[key]);
}

const ARABIC_DAYS_JS = [
  "الأحد",
  "الاثنين",
  "الثلاثاء",
  "الأربعاء",
  "الخميس",
  "الجمعة",
  "السبت",
];

document.addEventListener("DOMContentLoaded", () => {
  initPwaAndServiceWorker();
  initAthenaSplash();
  loadState();
});

let splashTimer = null;

function initAthenaSplash() {
  const splash = document.getElementById("athenaSplash");
  if (!splash) return;
  // Always play on page open/refresh (can be turned OFF anytime via Admin Settings -> feat_splash_intro)
  scheduleSplashDismiss();
}

function scheduleSplashDismiss() {
  if (splashTimer) clearTimeout(splashTimer);
  splashTimer = setTimeout(() => {
    dismissSplash();
  }, 1900);
}

function dismissSplash() {
  const splash = document.getElementById("athenaSplash");
  if (!splash || splash.classList.contains("hidden")) return;
  if (splashTimer) clearTimeout(splashTimer);
  splash.classList.add("fade-out");
  setTimeout(() => {
    splash.classList.add("hidden");
  }, 600);
}

function replayAthenaSplash() {
  const splash = document.getElementById("athenaSplash");
  if (!splash) return;
  // Clone inner HTML to cleanly restart CSS keyframes
  const html = splash.innerHTML;
  splash.classList.remove("hidden", "fade-out");
  splash.innerHTML = "";
  void splash.offsetWidth;
  splash.innerHTML = html;
  scheduleSplashDismiss();
}

async function apiFetch(url, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (csrfToken) {
    headers["X-CSRF-Token"] = csrfToken;
  }
  const res = await fetch(url, {
    ...options,
    headers,
  });
  const data = await res.json();
  if (data && data.csrf_token) {
    csrfToken = data.csrf_token;
  }
  if (!res.ok) {
    throw new Error(data.error || "حدث خطأ غير متوقع");
  }
  return data;
}

async function loadState() {
  try {
    const data = await apiFetch("/api/state");
    if (data.csrf_token) csrfToken = data.csrf_token;
    featureFlags = data.features || {};
    applyFeatureFlagsToDom();

    if (!isFeatOn("feat_splash_intro")) {
      const splash = document.getElementById("athenaSplash");
      if (splash) splash.classList.add("hidden");
    }

    const role = data.auth ? data.auth.role : "guest";
    currentAuthRole = role;

    if (role === "doctor") {
      document.getElementById("adminAppShell").classList.add("hidden");
      document.getElementById("loginModal").classList.add("hidden");
      const docData = await apiFetch("/api/doctor/me");
      renderDoctorPortal(docData);
      document.getElementById("doctorPortal").classList.remove("hidden");
      startDoctorNotificationPolling();
      maybeStartFirstTimeTour("doctor");
      return;
    }

    if (role === "guest") {
      // Auto-login saved doctor code if user chose "Remember me" on this mobile/browser
      const savedCode = localStorage.getItem(SAVED_DOCTOR_CODE_KEY);
      if (savedCode && isFeatOn("feat_doctor_portal")) {
        try {
          const autoRes = await apiFetch("/api/auth/doctor-login", {
            method: "POST",
            body: JSON.stringify({ access_code: savedCode, remember: true }),
          });
          currentAuthRole = "doctor";
          document.getElementById("loginModal").classList.add("hidden");
          document.getElementById("adminAppShell").classList.add("hidden");
          renderDoctorPortal(autoRes.doctor);
          document.getElementById("doctorPortal").classList.remove("hidden");
          startDoctorNotificationPolling();
          maybeStartFirstTimeTour("doctor");
          return;
        } catch (_) {
          localStorage.removeItem(SAVED_DOCTOR_CODE_KEY);
        }
      }
      document.getElementById("adminAppShell").classList.add("hidden");
      document.getElementById("doctorPortal").classList.add("hidden");
      openLoginScreen(isFeatOn("feat_doctor_portal") ? "doctor" : "admin", false);
      return;
    }

    // Admin view -> Home is Comprehensive Matrix directly
    document.getElementById("doctorPortal").classList.add("hidden");
    document.getElementById("loginModal").classList.add("hidden");
    document.getElementById("adminAppShell").classList.remove("hidden");
    appState = data;
    renderAll();
    maybeStartFirstTimeTour("admin");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function applyNewState(newState) {
  appState = newState;
  if (newState.features) {
    featureFlags = newState.features;
  }
  renderAll();
}

function applyFeatureFlagsToDom() {
  document.querySelectorAll("[data-feature]").forEach((el) => {
    const key = el.getAttribute("data-feature");
    el.classList.toggle("feature-disabled-hidden", !isFeatOn(key));
  });
  // Also hide doctor login tab if doctor portal is turned off
  const docTab = document.getElementById("loginTabDoctor");
  if (docTab) {
    docTab.classList.toggle("feature-disabled-hidden", !isFeatOn("feat_doctor_portal"));
    if (!isFeatOn("feat_doctor_portal")) {
      switchLoginTab("admin");
    }
  }
}

function renderAll() {
  if (!appState) return;
  const s = appState.settings;

  // Branding & Header
  document.getElementById("sidebarUniAr").textContent = s.university_name || "جامعة بابل";
  document.getElementById("sidebarUniEn").textContent = s.university_name_en || "University of Babylon";
  document.getElementById("headerExamTitle").textContent = s.exam_title || "نظام توزيع المراقبات الامتحانية";
  document.getElementById("headerCollegeName").textContent = s.college_name || "";
  document.getElementById("footerCollegeName").textContent = s.college_name || "";
  if (appState.auth && appState.auth.user) {
    document.getElementById("loggedInUser").textContent = appState.auth.user;
    const roleEl = document.getElementById("loggedInRoleLabel");
    if (roleEl && appState.auth.role_label) roleEl.textContent = appState.auth.role_label;
  }

  const semSel = document.getElementById("semesterSelect");
  if (s.semester && !Array.from(semSel.options).some((o) => o.value === s.semester)) {
    const opt = document.createElement("option");
    opt.value = s.semester;
    opt.textContent = s.semester;
    semSel.appendChild(opt);
  }
  if (s.semester) semSel.value = s.semester;

  renderKpisAndDraftBanner();
  populateMatrixFilters();
  renderMatrixTable();
  renderMatrixFooter();
  renderSetupTab();
  renderCommitteesTab();
  renderProctorsTab();
  renderAuditTab();
  renderSettingsTab();
  applyFeatureFlagsToDom();
}

/* ==================== NAVIGATION ==================== */
function switchTab(tabName) {
  document.querySelectorAll(".side-nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
}

async function updateSemester(val) {
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ semester: val }),
    });
    applyNewState(res.state);
    showToast(`تم تغيير الفصل إلى: ${val}`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== KPI CARDS & DRAFT BANNER ==================== */
function renderKpisAndDraftBanner() {
  const sum = appState.summary;
  const draft = appState.draft;

  document.getElementById("kpiPct").textContent = `${sum.completion_pct}%`;
  const circumference = 2 * Math.PI * 17; // ~106.81
  const offset = circumference - (sum.completion_pct / 100) * circumference;
  document.getElementById("kpiDonutCircle").style.strokeDashoffset = offset.toFixed(1);

  document.getElementById("kpiAssigned").textContent = sum.total_assigned_slots;
  document.getElementById("kpiVacant").textContent = sum.vacant_slots;
  document.getElementById("kpiDays").textContent = sum.active_days_count;
  document.getElementById("kpiHalls").textContent = sum.active_halls_count;
  document.getElementById("kpiProctors").textContent = sum.active_proctors_count;

  const banner = document.getElementById("draftBanner");
  const badge = banner.querySelector(".draft-badge");
  const info = document.getElementById("draftInfoText");
  const btnUndo = document.getElementById("btnUndo");
  const btnRevert = document.getElementById("btnRevertOrig");

  if (draft.active) {
    banner.classList.remove("saved-state");
    badge.textContent = "✏️ وضع تعديل المسودة نشط";
    info.textContent = "يمكنك إجراء التعديلات على التوزيع حالياً، وسيتم اعتمادها عند الحفظ.";
  } else {
    banner.classList.add("saved-state");
    badge.textContent = "✓ التوزيع معتمد ومحفوظ";
    info.textContent = "أي تعديل جديد على المصفوفة سيفتح وضع المسودة تلقائياً مع إمكانية التراجع.";
  }

  btnUndo.disabled = !draft.can_undo;
  btnRevert.disabled = !draft.has_original;
}

/* ==================== DRAFT ACTIONS ==================== */
async function saveDraft() {
  try {
    const res = await apiFetch("/api/draft/save", { method: "POST" });
    applyNewState(res.state);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function undoDraftStep() {
  try {
    const res = await apiFetch("/api/draft/undo", { method: "POST" });
    applyNewState(res.state);
    showToast(res.message, "info");
  } catch (err) {
    showToast(err.message, "warning");
  }
}

async function discardDraft() {
  if (!confirm("هل تريد إلغاء تعديلات المسودة والعودة لآخر نسخة معتمدة؟")) return;
  try {
    const res = await apiFetch("/api/draft/discard", { method: "POST" });
    applyNewState(res.state);
    showToast(res.message, "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function revertToOriginal() {
  if (!confirm("هل تريد الرجوع إلى نسخة التوزيع التلقائي الأصلية؟")) return;
  try {
    const res = await apiFetch("/api/draft/revert-original", { method: "POST" });
    applyNewState(res.state);
    showToast(res.message, "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== MATRIX FILTERS & RENDER ==================== */
function populateMatrixFilters() {
  const daySel = document.getElementById("filterDay");
  const prevDay = daySel.value;
  daySel.innerHTML =
    `<option value="">جميع الأيام</option>` +
    appState.exam_days
      .filter((d) => d.is_active)
      .map((d) => `<option value="${d.id}">${d.day_name} ${d.short_date} (${d.subject_note || d.exam_date})</option>`)
      .join("");
  daySel.value = prevDay;

  const deptSel = document.getElementById("filterDept");
  const prevDept = deptSel.value;
  deptSel.innerHTML =
    `<option value="">جميع الأقسام</option>` +
    appState.departments.map((dep) => `<option value="${escapeAttr(dep)}">${escapeHtml(dep)}</option>`).join("");
  deptSel.value = prevDept;
}

function renderMatrixTable() {
  const s = appState.settings;
  document.getElementById("printCollegeName").textContent = s.college_name || "";
  document.getElementById("printExamTitle").textContent = `${s.exam_title || ""} — ${s.semester || ""}`;
  document.getElementById("printPeriodMeta").textContent = `الفترة: ${s.start_date} إلى ${s.end_date}`;

  const filterDayId = document.getElementById("filterDay").value;
  const filterDept = document.getElementById("filterDept").value;
  const filterStatus = document.getElementById("filterStatus").value;
  const searchQuery = (document.getElementById("matrixSearch").value || "").trim().toLowerCase();

  let activeDays = appState.exam_days.filter((d) => d.is_active);
  if (filterDayId) {
    activeDays = activeDays.filter((d) => String(d.id) === filterDayId);
  }

  let activeHalls = appState.halls.filter((h) => h.active);
  if (filterDept) {
    activeHalls = activeHalls.filter((h) => h.department === filterDept);
  }

  const thead = document.getElementById("matrixThead");
  const tbody = document.getElementById("matrixTbody");

  if (activeDays.length === 0 || activeHalls.length === 0) {
    thead.innerHTML = "";
    tbody.innerHTML = `
      <tr>
        <td style="padding:40px;text-align:center;">
          <p style="font-weight:800;font-size:15px;">لا توجد بيانات مطابقة للفلاتر الحالية.</p>
          <p class="muted small" style="margin-top:4px;">يمكنك تعديل الفلاتر أو إضافة أيام وقاعات من شريط الأدوات أعلاه.</p>
        </td>
      </tr>`;
    return;
  }

  // Group assignments by (day_id, hall_id)
  const assignMap = {};
  appState.assignments.forEach((a) => {
    const key = `${a.exam_day_id}_${a.hall_id}`;
    if (!assignMap[key]) assignMap[key] = [];
    assignMap[key].push(a);
  });

  // Compute per-hall totals for the header pills
  const hallHeaderHtml = activeHalls
    .map((h) => {
      let hallAssigned = 0;
      let hallReq = 0;
      activeDays.forEach((d) => {
        const cfg = appState.cell_configs[`${d.id}_${h.id}`];
        if (cfg && !cfg.is_hall_used) return;
        const reqP = cfg ? cfg.required_proctors : h.default_proctors;
        hallReq += 1 + reqP;
        hallAssigned += (assignMap[`${d.id}_${h.id}`] || []).length;
      });
      const hasVac = hallAssigned < hallReq;
      return `
        <th>
          <div class="hall-header-name">${escapeHtml(h.name)}</div>
          <div class="hall-header-stepper" title="الموزّع / المطلوب: ${hallAssigned}/${hallReq} — استخدم + و − لتغيير السعة الافتراضية (حالياً: 1 مدير + ${h.default_proctors} مراقب)">
            <button class="hdr-step-btn" onclick="adjustHallDefaultProctors(${h.id}, ${Math.max(0, h.default_proctors - 1)})">−</button>
            <span class="pill-count ${hasVac ? "has-vacant" : ""}">${hallAssigned}/${hallReq}</span>
            <button class="hdr-step-btn" onclick="adjustHallDefaultProctors(${h.id}, ${Math.min(8, h.default_proctors + 1)})">+</button>
          </div>
        </th>
      `;
    })
    .join("");

  thead.innerHTML = `
    <tr>
      <th class="col-day-th">اليوم والتاريخ<br/><small style="font-weight:600;color:#475569;">الجلسة والمادة</small></th>
      ${hallHeaderHtml}
      <th class="col-ops-th">العمليات ⚙️</th>
    </tr>
  `;

  // Body rows
  tbody.innerHTML = activeDays
    .map((day) => {
      const cellsHtml = activeHalls
        .map((hall) => {
          const cellKey = `${day.id}_${hall.id}`;
          const cfg = appState.cell_configs[cellKey];
          const isUsed = cfg ? cfg.is_hall_used : true;
          const reqProctors = cfg ? cfg.required_proctors : hall.default_proctors;

          if (!isUsed) {
            return `
              <td class="m-cell-unused">
                <div class="unused-box" onclick="updateCellConfig(${day.id}, ${hall.id}, ${reqProctors}, true)" title="اضغط لإعادة تفعيل القاعة في هذا اليوم">
                  <span class="unused-icon">🚫</span>
                  <strong>قاعة غير مستخدمة</strong>
                  <small>اضغط للتفعيل</small>
                </div>
              </td>
            `;
          }

          const cellAssigns = assignMap[cellKey] || [];
          const manager = cellAssigns.find((a) => a.role === "manager");
          const proctors = cellAssigns
            .filter((a) => a.role === "proctor")
            .sort((a, b) => a.slot_index - b.slot_index);

          const totalReq = 1 + reqProctors;
          const totalFilled = cellAssigns.length;
          const isVacant = totalFilled < totalReq;

          // Status filter dimming
          let dimCell = false;
          if (filterStatus === "vacant" && !isVacant) dimCell = true;
          if (filterStatus === "complete" && isVacant) dimCell = true;

          // Search highlighting
          let cellHasSearchMatch = false;
          const matchesSearch = (a) => {
            if (!searchQuery) return false;
            return (
              a.proctor_name.toLowerCase().includes(searchQuery) ||
              String(a.proctor_code).toLowerCase().includes(searchQuery)
            );
          };

          const allEntries = [];
          if (manager) allEntries.push(manager);
          proctors.forEach((p) => allEntries.push(p));

          const linesHtml = allEntries
            .map((a) => {
              const hit = matchesSearch(a);
              if (hit) cellHasSearchMatch = true;
              const isMgr = a.role === "manager";
              return `
                <div class="proctor-line ${hit ? "search-hit" : ""}">
                  <div class="proctor-line-main"
                       title="اضغط لتبديل / استبدال ${escapeAttr(a.proctor_name)}"
                       onclick="openPicker({mode:'replace', assignment_id:${a.id}, exam_day_id:${day.id}, hall_id:${hall.id}, role:'${a.role}', day_label:'${escapeJs(day.day_name + ' ' + day.short_date)}', hall_name:'${escapeJs(hall.name)}'})">
                    <span class="code-tag">[${escapeHtml(a.proctor_code)}]</span>
                    <span class="pname-text">${escapeHtml(a.proctor_name)}</span>
                    ${isMgr ? `<span class="mgr-badge">مدير</span>` : ""}
                  </div>
                  <div class="proctor-line-actions">
                    ${
                      !isMgr
                        ? `<button class="tiny-btn promote" title="تعيين كـ مدير القاعة"
                             onclick="promoteToManager(${a.id})">⭐</button>`
                        : ""
                    }
                    <button class="tiny-btn" title="${isMgr ? "تغيير مدير القاعة" : "تبديل"}"
                      onclick="openPicker({mode:'replace', assignment_id:${a.id}, exam_day_id:${day.id}, hall_id:${hall.id}, role:'${a.role}', day_label:'${escapeJs(day.day_name + ' ' + day.short_date)}', hall_name:'${escapeJs(hall.name)}'})">⇄</button>
                    <button class="tiny-btn del" title="إزالة"
                      onclick="deleteAssignment(${a.id})">×</button>
                  </div>
                </div>
              `;
            })
            .join("");

          if (searchQuery && !cellHasSearchMatch) dimCell = true;

          const missingMgr = !manager;
          const missingProcs = Math.max(0, reqProctors - proctors.length);
          const pickManagerBtn = missingMgr
            ? `<button class="btn-pick-manager no-print"
                 onclick="openPicker({mode:'add', exam_day_id:${day.id}, hall_id:${hall.id}, role:'manager', allow_role_switch:true, day_label:'${escapeJs(day.day_name + ' ' + day.short_date)}', hall_name:'${escapeJs(hall.name)}'})">
                 ⭐ اختيار مدير القاعة
               </button>`
            : "";

          let vacantNote = "";
          if (missingProcs > 0) {
            vacantNote = `<div class="vacant-hint-line">• ${missingProcs} مراقب شاغر</div>`;
          }

          return `
            <td class="m-cell ${dimCell ? "search-dim" : ""}">
              ${pickManagerBtn}
              ${linesHtml}
              ${vacantNote}
              <div class="cell-bottom-row">
                <button class="btn-add-in-cell"
                  onclick="openPicker({mode:'add', exam_day_id:${day.id}, hall_id:${hall.id}, role:'proctor', allow_role_switch:true, day_label:'${escapeJs(day.day_name + ' ' + day.short_date)}', hall_name:'${escapeJs(hall.name)}'})">
                  + إضافة مراقب
                </button>
                ${
                  isFeatOn("feat_unused_hall_toggle")
                    ? `<button class="btn-cell-unused-toggle" title="تعطيل القاعة في هذا اليوم (قاعة غير مستخدمة)"
                         onclick="updateCellConfig(${day.id}, ${hall.id}, ${reqProctors}, false)">☐</button>`
                    : ""
                }
              </div>
            </td>
          `;
        })
        .join("");

      return `
        <tr>
          <td class="day-td">
            <div class="day-line-top">
              <span>📅</span>
              <span>${escapeHtml(day.day_name)} ${escapeHtml(day.short_date)}</span>
            </div>
            <div class="day-line-time">🕒 ${escapeHtml(day.exam_time)}</div>
            ${day.subject_note ? `<div class="day-line-subj">📖 ${escapeHtml(day.subject_note)}</div>` : ""}
          </td>
          ${cellsHtml}
          <td class="ops-td">
            <div class="ops-btn-row">
              ${
                isFeatOn("feat_auto_distribute")
                  ? `<button class="ops-icon-btn" title="توزيع تلقائي للمقاعد الشاغرة في هذا اليوم فقط" onclick="runAutoDistribute(false, ${day.id})">⇄</button>`
                  : ""
              }
              <button class="ops-icon-btn" title="تعديل اليوم والمادة والوقت" onclick="openExamDayModal(${day.id})">✏️</button>
              <button class="ops-icon-btn danger" title="تفريغ تكليفات هذا اليوم" onclick="clearSingleDay(${day.id}, '${escapeJs(day.day_name + ' ' + day.short_date)}')">🗑️</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function renderMatrixFooter() {
  const sum = appState.summary;
  document.getElementById("ftVacant").textContent = sum.vacant_slots;
  document.getElementById("ftAssigned").textContent = sum.total_assigned_slots;
  document.getElementById("ftTotal").textContent = sum.total_required_slots;

  const chipsEl = document.getElementById("rankSummaryChips");
  chipsEl.innerHTML = appState.rank_summary
    .map(
      (r, idx) => `
      <div class="rank-stat-chip rc-tone-${idx % 6}" title="${escapeAttr(r.name)}">
        <span class="rc-lbl">${escapeHtml(r.short_name)}</span>
        <span class="rc-num">${r.count}</span>
      </div>`
    )
    .join("");
}

async function adjustHallDefaultProctors(hallId, newCount) {
  try {
    const res = await apiFetch(`/api/halls/${hallId}`, {
      method: "PUT",
      body: JSON.stringify({ default_proctors: newCount }),
    });
    applyNewState(res.state);
    showToast(`تم تحديث سعة القاعة إلى مدير + ${newCount} مراقب.`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function clearSingleDay(dayId, label) {
  if (!confirm(`هل تريد تفريغ جميع المراقبين في يوم (${label})؟`)) return;
  try {
    const res = await apiFetch(`/api/exam-days/${dayId}/clear`, { method: "POST" });
    applyNewState(res.state);
    showToast(`تم تفريغ تكليفات يوم ${label}.`, "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== SMART PROCTOR PICKER (REPLACE OR SWAP HALLS) ==================== */
async function openPicker(ctx) {
  pickerContext = ctx;
  pickerSwapMode = "all";
  const roleToggle = document.getElementById("pickerRoleToggle");
  const swapTabs = document.getElementById("pickerSwapTabs");

  if (ctx.mode === "add" && ctx.allow_role_switch) {
    roleToggle.classList.remove("hidden");
    swapTabs.classList.add("hidden");
    updatePickerRoleButtons(ctx.role);
  } else if (ctx.mode === "replace" && isFeatOn("feat_hall_swap")) {
    roleToggle.classList.add("hidden");
    swapTabs.classList.remove("hidden");
    updateSwapModeTabsUI();
  } else {
    roleToggle.classList.add("hidden");
    swapTabs.classList.add("hidden");
    if (ctx.mode === "replace") pickerSwapMode = "free";
  }

  updatePickerHeading();
  document.getElementById("pickerSearch").value = "";
  document.getElementById("pickerExcludedDetails").open = false;
  openModal("pickerModal");
  await fetchPickerCandidates();
}

function setPickerSwapMode(mode) {
  pickerSwapMode = mode;
  updateSwapModeTabsUI();
  filterPickerList();
}

function updateSwapModeTabsUI() {
  document.querySelectorAll("#pickerSwapTabs .swap-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === pickerSwapMode);
  });
}

function updatePickerRoleButtons(role) {
  document.getElementById("roleBtnManager").classList.toggle("active", role === "manager");
  document.getElementById("roleBtnProctor").classList.toggle("active", role === "proctor");
}

async function switchPickerRole(newRole) {
  if (!pickerContext) return;
  pickerContext.role = newRole;
  updatePickerRoleButtons(newRole);
  updatePickerHeading();
  await fetchPickerCandidates();
}

function updatePickerHeading() {
  const ctx = pickerContext;
  const isMgr = ctx.role === "manager";
  const title =
    ctx.mode === "replace"
      ? isMgr
        ? "استبدال أو تبادل مدير القاعة"
        : "استبدال أو تبادل المراقب"
      : isMgr
      ? "تعيين مدير قاعة"
      : "إضافة مراقب للقاعة";

  document.getElementById("pickerTitle").textContent = title;
  document.getElementById("pickerSubtitle").textContent =
    ctx.mode === "replace"
      ? `${ctx.day_label} — ${ctx.hall_name} | يمكنك الاستبدال بمراقب متاح أو تبادل القاعتين مع مراقب مكلّف في قاعة أخرى اليوم`
      : `${ctx.day_label} — ${ctx.hall_name} (يختفي تلقائياً كل من لديه مراقبة أخرى في نفس اليوم)`;
}

async function fetchPickerCandidates() {
  document.getElementById("pickerAvailableList").innerHTML =
    `<p class="muted" style="padding:12px;">جاري تحميل قائمة التدريسيين...</p>`;
  try {
    const params = new URLSearchParams({
      exam_day_id: pickerContext.exam_day_id,
      role: pickerContext.role,
    });
    if (pickerContext.assignment_id) {
      params.set("replace_assignment_id", pickerContext.assignment_id);
    }
    pickerRawData = await apiFetch(`/api/available-proctors?${params.toString()}`);
    filterPickerList();
  } catch (err) {
    showToast(err.message, "error");
    closeModal("pickerModal");
  }
}

function filterPickerList() {
  if (!pickerRawData) return;
  const q = (document.getElementById("pickerSearch").value || "").trim().toLowerCase();
  const isReplace = pickerContext && pickerContext.mode === "replace";

  const avail = (pickerRawData.available || []).filter(
    (p) =>
      !q ||
      p.name.toLowerCase().includes(q) ||
      String(p.code).toLowerCase().includes(q) ||
      p.rank_name.toLowerCase().includes(q) ||
      (p.department || "").toLowerCase().includes(q)
  );

  const assignedOther = (pickerRawData.assigned_today || []).filter(
    (p) =>
      !q ||
      p.name.toLowerCase().includes(q) ||
      String(p.code).toLowerCase().includes(q) ||
      (p.hall_name || "").toLowerCase().includes(q) ||
      (p.department || "").toLowerCase().includes(q)
  );

  if (isReplace) {
    document.getElementById("countFreeTab").textContent = avail.length;
    document.getElementById("countSwapTab").textContent = assignedOther.length;
    document.getElementById("countAllTab").textContent = avail.length + assignedOther.length;
  }

  const listEl = document.getElementById("pickerAvailableList");
  let htmlParts = [];

  const renderFreeItem = (p) => {
    const commTags = [];
    if (p.is_exam_committee) commTags.push(`<span class="badge badge-purple">لجنة امتحانية</span>`);
    if (p.is_scientific_committee) commTags.push(`<span class="badge badge-amber">لجنة علمية</span>`);
    const mgrTag =
      pickerContext.role === "manager" && p.can_be_manager && p.manager_priority <= 2
        ? `<span class="badge badge-green">مرشح مثالي للإدارة</span>`
        : "";

    return `
      <div class="picker-item" onclick="selectProctorFromPicker(${p.id})">
        <div>
          <div style="font-weight:800;font-size:13.5px;">
            <span class="code-tag">[${escapeHtml(p.code)}]</span> ${escapeHtml(p.name)}
            <span class="badge badge-green" style="margin-right:4px;">متاح اليوم</span>
          </div>
          <div class="muted small" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:3px;">
            <span>${escapeHtml(p.rank_short)} • ${escapeHtml(p.department || "")}</span>
            ${commTags.join("")}
            ${mgrTag}
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">
          <span class="badge badge-blue">متبقي ${p.remaining_quota}/${p.effective_quota}</span>
          <span class="btn btn-approve btn-sm">${isReplace ? "استبدال" : "إضافة"}</span>
        </div>
      </div>`;
  };

  const renderSwapItem = (p) => {
    const sameHallNote =
      p.hall_id === pickerContext.hall_id
        ? `مضاف في نفس القاعة (${p.assigned_role_ar})`
        : `مضاف حالياً في: ${p.hall_name} (${p.assigned_role_ar})`;
    return `
      <div class="picker-item assigned-other-hall" onclick="swapAssignments(${pickerContext.assignment_id}, ${p.assignment_id})">
        <div>
          <div style="font-weight:800;font-size:13.5px;">
            <span class="code-tag">[${escapeHtml(p.code)}]</span> ${escapeHtml(p.name)}
            <span class="badge badge-amber" style="margin-right:4px;">📍 ${escapeHtml(sameHallNote)}</span>
          </div>
          <div class="muted small" style="margin-top:3px;">
            ${escapeHtml(p.rank_short)} • ${escapeHtml(p.department || "")} — سينتقل كل منهما إلى قاعة الآخر فوراً
          </div>
        </div>
        <div style="flex-shrink:0;">
          <span class="btn btn-primary-bright btn-sm">⇄ تبادل القاعتين</span>
        </div>
      </div>`;
  };

  if (!isReplace) {
    htmlParts = avail.map(renderFreeItem);
  } else {
    if (pickerSwapMode === "all" || pickerSwapMode === "free") {
      if (avail.length > 0 && pickerSwapMode === "all") {
        htmlParts.push(`<div class="picker-section-title">✅ مراقبون متاحون اليوم (غير مكلّفين في أي قاعة)</div>`);
      }
      htmlParts.push(...avail.map(renderFreeItem));
    }
    if (pickerSwapMode === "all" || pickerSwapMode === "swap") {
      if (assignedOther.length > 0 && pickerSwapMode === "all") {
        htmlParts.push(`<div class="picker-section-title">⇄ مراقبون مكلّفون حالياً في قاعات أخرى اليوم (تبادل المواقع بين القاعتين)</div>`);
      }
      htmlParts.push(...assignedOther.map(renderSwapItem));
    }
  }

  if (htmlParts.length === 0) {
    listEl.innerHTML = `
      <div style="text-align:center;padding:22px;color:#64748b;">
        <strong>لا توجد نتائج مطابقة حالياً.</strong>
        <p class="small" style="margin-top:4px;">جرّب تغيير البحث أو التبديل بين تبويب المتاحين وتبويب التبادل بين القاعات.</p>
      </div>`;
  } else {
    listEl.innerHTML = htmlParts.join("");
  }

  const excluded = isReplace
    ? [
        ...(pickerRawData.hidden_unavailable || []),
        ...(pickerRawData.hidden_quota_full || []),
      ]
    : [
        ...(pickerRawData.hidden_same_day || []),
        ...(pickerRawData.hidden_unavailable || []),
        ...(pickerRawData.hidden_quota_full || []),
      ];

  document.getElementById("pickerExcludedSummary").textContent = isReplace
    ? `عرض التدريسيين المستبعدين (إجازة أو نفاد رصيد) (${excluded.length})`
    : `عرض التدريسيين المخفيين تلقائياً في هذا اليوم (${excluded.length})`;

  document.getElementById("pickerExcludedList").innerHTML = excluded.length
    ? excluded
        .map(
          (e) => `
          <div class="excluded-row">
            <strong>[${escapeHtml(e.code || "")}] ${escapeHtml(e.name)}</strong>
            <span>${escapeHtml(e.reason)}</span>
          </div>`
        )
        .join("")
    : `<p class="muted small">لا يوجد تدريسيون مستبعدون.</p>`;
}

async function swapAssignments(assignmentAId, assignmentBId) {
  try {
    const res = await apiFetch("/api/assignments/swap", {
      method: "POST",
      body: JSON.stringify({
        assignment_a_id: assignmentAId,
        assignment_b_id: assignmentBId,
      }),
    });
    closeModal("pickerModal");
    applyNewState(res.state);
    showToast(res.message || "تم تبادل القاعتين بنجاح.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function selectProctorFromPicker(proctorId) {
  if (!pickerContext) return;
  try {
    let res;
    if (pickerContext.mode === "replace") {
      res = await apiFetch(`/api/assignments/${pickerContext.assignment_id}`, {
        method: "PUT",
        body: JSON.stringify({ proctor_id: proctorId }),
      });
      showToast("تم تبديل التدريسي بنجاح.", "success");
    } else {
      res = await apiFetch("/api/assignments", {
        method: "POST",
        body: JSON.stringify({
          exam_day_id: pickerContext.exam_day_id,
          hall_id: pickerContext.hall_id,
          proctor_id: proctorId,
          role: pickerContext.role,
        }),
      });
      showToast("تمت الإضافة للمصفوفة بنجاح.", "success");
    }
    closeModal("pickerModal");
    applyNewState(res.state);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteAssignment(assignmentId) {
  try {
    const res = await apiFetch(`/api/assignments/${assignmentId}`, { method: "DELETE" });
    applyNewState(res.state);
    showToast("تمت إزالة التكليف.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function promoteToManager(assignmentId) {
  try {
    const res = await apiFetch(`/api/assignments/${assignmentId}/set-manager`, { method: "POST" });
    applyNewState(res.state);
    showToast(res.message || "تم تعيين مدير القاعة بنجاح.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function updateCellConfig(examDayId, hallId, requiredProctors, isHallUsed) {
  try {
    const res = await apiFetch("/api/cell-config", {
      method: "POST",
      body: JSON.stringify({
        exam_day_id: examDayId,
        hall_id: hallId,
        required_proctors: requiredProctors,
        is_hall_used: isHallUsed,
      }),
    });
    applyNewState(res.state);
    showToast(isHallUsed ? "تم تفعيل القاعة." : "تم تعيين القاعة كـ (غير مستخدمة).", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function runAutoDistribute(clearExisting, examDayId = null, skipManagers = false) {
  if (
    clearExisting &&
    !confirm("هل تريد مسح التوزيع الحالي وإعادة تشغيل التوزيع التلقائي من الصفر؟")
  ) {
    return;
  }
  try {
    const payload = { clear_existing: clearExisting, skip_managers: Boolean(skipManagers) };
    if (examDayId !== null && examDayId !== undefined) {
      payload.exam_day_id = examDayId;
    }
    const res = await apiFetch("/api/auto-distribute", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    applyNewState(res.state);
    const hasUnfilled = (res.unfilled_managers || 0) + (res.unfilled_proctors || 0) > 0;
    showToast(res.message, hasUnfilled ? "warning" : "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function clearAllAssignments() {
  if (!confirm("هل تريد تفريغ جميع التكليفات من المصفوفة؟")) return;
  try {
    const res = await apiFetch("/api/assignments/clear", { method: "POST" });
    applyNewState(res.state);
    showToast("تم تفريغ الجدول بالكامل.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== WHATSAPP & VIBER NOTIFICATIONS MODAL ==================== */
function formatPhoneForInternational(phone) {
  let digits = String(phone || "").replace(/[^\d+]/g, "");
  if (!digits) return "";
  if (digits.startsWith("+")) digits = digits.slice(1);
  if (digits.startsWith("00")) digits = digits.slice(2);
  // Convert Iraqi local mobile (07XXXXXXXXX) to international 9647XXXXXXXXX
  if (digits.startsWith("07") && digits.length === 11) {
    digits = "964" + digits.slice(1);
  }
  return digits;
}

function buildWhatsAppUrl(phone, msg) {
  const intl = formatPhoneForInternational(phone);
  return intl
    ? `https://wa.me/${intl}?text=${encodeURIComponent(msg)}`
    : `https://wa.me/?text=${encodeURIComponent(msg)}`;
}

function buildViberUrl(msg) {
  return `viber://forward?text=${encodeURIComponent(msg)}`;
}

function channelLabelAr(ch) {
  if (ch === "whatsapp") return "💬 واتساب فقط";
  if (ch === "viber") return "📱 فايبر فقط";
  return "💬+📱 واتساب وفايبر";
}

function openViberModal() {
  document.getElementById("viberSearch").value = "";
  const cf = document.getElementById("viberChannelFilter");
  if (cf) cf.value = "all";
  populateNotifCenterStats();
  switchNotifCenterTab("messaging");
  renderViberList();
  openModal("viberModal");
}

function switchNotifCenterTab(tabName) {
  document.querySelectorAll("#notifCenterTabs .swap-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.ntab === tabName);
  });
  const pInstant = document.getElementById("notifPanelInstant");
  const pMsg = document.getElementById("notifPanelMessaging");
  if (pInstant) pInstant.classList.toggle("hidden", tabName !== "instant");
  if (pMsg) pMsg.classList.toggle("hidden", tabName !== "messaging");
}

function populateNotifCenterStats() {
  const ns = appState?.notifications_summary || {};
  const subEl = document.getElementById("notifStatSubscribed");
  const devEl = document.getElementById("notifStatDevices");
  const sentEl = document.getElementById("notifStatSent");
  if (subEl) subEl.textContent = ns.subscribed_proctors ?? 0;
  if (devEl) devEl.textContent = ns.push_devices ?? 0;
  if (sentEl) sentEl.textContent = ns.total_sent ?? 0;

  const daySel = document.getElementById("notifDaySelect");
  if (daySel && appState?.exam_days) {
    const activeDays = appState.exam_days.filter((d) => d.is_active);
    daySel.innerHTML = activeDays.length
      ? activeDays
          .map(
            (d) =>
              `<option value="${d.id}">${escapeHtml(d.day_name)} ${escapeHtml(d.short_date)} (${escapeHtml(d.exam_date)})${d.subject_note ? " — " + escapeHtml(d.subject_note) : ""}</option>`
          )
          .join("")
      : `<option value="">لا توجد أيام امتحانية</option>`;
  }
}

async function sendInstantNotification(mode, proctorId = null) {
  const payload = { mode };
  if (mode === "day_reminder") {
    const dayId = document.getElementById("notifDaySelect")?.value;
    if (dayId) payload.exam_day_id = Number(dayId);
  } else if (mode === "custom_all") {
    const title = (document.getElementById("notifCustomTitle")?.value || "").trim();
    const body = (document.getElementById("notifCustomBody")?.value || "").trim();
    if (!title || !body) {
      showToast("يرجى كتابة عنوان الإشعار ونص الرسالة أولاً.", "warning");
      return;
    }
    payload.title = title;
    payload.body = body;
    payload.only_assigned = Boolean(document.getElementById("notifOnlyAssigned")?.checked);
  } else if (mode === "single") {
    payload.proctor_id = proctorId;
  }

  try {
    const res = await apiFetch("/api/notifications/send", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    applyNewState(res.state);
    populateNotifCenterStats();
    if (mode === "custom_all") {
      document.getElementById("notifCustomTitle").value = "";
      document.getElementById("notifCustomBody").value = "";
    }
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function buildViberMessage(p) {
  const s = appState ? appState.settings : currentDoctorData?.settings || {};
  const lines = [
    `السلام عليكم ${p.name} المحترم/ة،`,
    `تذكير من اللجنة الامتحانية (${s.college_name || ""}) بجدول مراقباتكم لـ ${s.semester || ""}:`,
  ];
  (p.assigned_details || []).forEach((d, idx) => {
    const roleLabel = d.role === "manager" ? "مدير قاعة" : "مراقب";
    lines.push(
      `${idx + 1}. ${d.day_name} (${d.exam_date}) الساعة ${d.exam_time} — ${d.hall_name} (${roleLabel})${d.subject_note ? " - " + d.subject_note : ""}`
    );
  });
  if (p.access_code) {
    lines.push(`رابط النظام: ${window.location.origin}`);
    lines.push(`كود الدخول الخاص بك لمعرفة قاعاتك عبر النظام: ${p.access_code}`);
  }
  lines.push("مع التقدير، اللجنة الامتحانية.");
  return lines.join("\n");
}

function renderViberList() {
  const q = (document.getElementById("viberSearch").value || "").trim().toLowerCase();
  const chFilter = document.getElementById("viberChannelFilter")?.value || "all";

  const list = appState.proctors.filter((p) => {
    if (!p.assigned_details.length) return false;
    if (
      q &&
      !p.name.toLowerCase().includes(q) &&
      !String(p.code).includes(q) &&
      !(p.phone || "").includes(q)
    ) {
      return false;
    }
    const ch = p.notify_channel || "both";
    if (chFilter === "whatsapp" && ch === "viber") return false;
    if (chFilter === "viber" && ch === "whatsapp") return false;
    return true;
  });

  const el = document.getElementById("viberList");
  if (!list.length) {
    el.innerHTML = `<p class="muted" style="text-align:center;padding:24px;">لا توجد مراقبات موزعة مطابقة حالياً لإرسال إشعار بها.</p>`;
    return;
  }

  el.innerHTML = list
    .map((p) => {
      const msg = buildViberMessage(p);
      const waLink = buildWhatsAppUrl(p.phone, msg);
      const viberLink = buildViberUrl(msg);
      const ch = p.notify_channel || "both";

      return `
        <div class="viber-card">
          <div class="viber-card-head">
            <div>
              <strong>[${escapeHtml(p.code)}] ${escapeHtml(p.name)}</strong>
              <span class="muted small" style="margin-right:6px;">${escapeHtml(p.phone || "بدون رقم هاتف")}</span>
              <span class="badge badge-blue" style="margin-right:4px;">${channelLabelAr(ch)}</span>
              ${p.push_subscribed ? `<span class="badge badge-green" style="margin-right:4px;">🔔 موبايل مفعّل</span>` : ""}
            </div>
            <div class="btn-group-sm">
              <button class="btn btn-primary-bright btn-sm" onclick="sendInstantNotification('single', ${p.id})">🔔 إشعار فوري</button>
              <button class="btn btn-white btn-sm" onclick="copyProctorViberMessage(${p.id})">📋 نسخ</button>
              ${
                ch !== "viber"
                  ? `<a class="btn btn-whatsapp btn-sm" href="${waLink}" target="_blank" rel="noopener">💬 واتساب</a>`
                  : ""
              }
              ${
                ch !== "whatsapp"
                  ? `<a class="btn btn-viber btn-sm" href="${viberLink}">📱 فايبر</a>`
                  : ""
              }
            </div>
          </div>
          <div class="viber-msg">${escapeHtml(msg)}</div>
        </div>
      `;
    })
    .join("");
}

function copyProctorViberMessage(proctorId) {
  if (!appState || !appState.proctors) return;
  const p = appState.proctors.find((x) => x.id === proctorId);
  if (!p) return;
  copyText(buildViberMessage(p));
}

function copyAllViberMessages() {
  const allMsgs = appState.proctors
    .filter((p) => p.assigned_details.length > 0)
    .map((p) => buildViberMessage(p))
    .join("\n\n---------------------------------\n\n");
  if (!allMsgs) {
    showToast("لا توجد رسائل للنسخ.", "warning");
    return;
  }
  copyText(allMsgs);
}

function copyText(text) {
  navigator.clipboard.writeText(text).then(
    () => showToast("تم نسخ نص التذكير بنجاح!", "success"),
    () => showToast("تعذر النسخ التلقائي.", "warning")
  );
}

/* ==================== TAB: HOME / EXAM SETUP ==================== */
function renderSetupTab() {
  const s = appState.settings;
  const sum = appState.summary;

  const startEl = document.getElementById("setupStartDate");
  if (!startEl.dataset.initialized) {
    startEl.value = s.start_date || "2026-06-07";
    document.getElementById("setupEndDate").value = s.end_date || "2026-06-18";
    document.getElementById("setupExamTime").value = s.exam_time || "09:00 صباحاً";
    startEl.dataset.initialized = "1";
    generateSetupDays(true);
  }

  document.getElementById("setupHallsCount").textContent = sum.active_halls_count;
  document.getElementById("setupProctorsCount").textContent = sum.active_proctors_count;
  document.getElementById("setupTotalQuota").textContent = sum.total_effective_quota;
}

function generateSetupDays(useExistingDb = false) {
  const startStr = document.getElementById("setupStartDate").value;
  const endStr = document.getElementById("setupEndDate").value;
  const defaultTime = document.getElementById("setupExamTime").value || "09:00 صباحاً";

  if (!startStr || !endStr || startStr > endStr) {
    setupDraftDays = [];
    renderSetupDaysGrid();
    return;
  }

  const existingByDate = {};
  (appState?.exam_days || []).forEach((d) => (existingByDate[d.exam_date] = d));
  const prevByDate = {};
  setupDraftDays.forEach((d) => (prevByDate[d.exam_date] = d));

  const list = [];
  const cur = new Date(startStr + "T00:00:00");
  const end = new Date(endStr + "T00:00:00");
  let safety = 0;

  while (cur <= end && safety < 90) {
    const iso = formatIsoDate(cur);
    const dow = cur.getDay();
    const isWeekend = dow === 5 || dow === 6;
    const dbDay = existingByDate[iso];
    const prev = prevByDate[iso];

    let isActive, note, time;
    if (useExistingDb && appState.exam_days.length > 0) {
      isActive = Boolean(dbDay && dbDay.is_active);
      note = dbDay ? dbDay.subject_note || "" : "";
      time = dbDay ? dbDay.exam_time || defaultTime : defaultTime;
    } else if (prev) {
      isActive = prev.is_active;
      note = prev.subject_note;
      time = prev.exam_time;
    } else if (dbDay) {
      isActive = Boolean(dbDay.is_active);
      note = dbDay.subject_note || "";
      time = dbDay.exam_time || defaultTime;
    } else {
      isActive = !isWeekend;
      note = "";
      time = defaultTime;
    }

    list.push({
      exam_date: iso,
      day_name: ARABIC_DAYS_JS[dow],
      is_weekend: isWeekend,
      is_active: isActive,
      subject_note: note,
      exam_time: time,
    });
    cur.setDate(cur.getDate() + 1);
    safety++;
  }

  setupDraftDays = list;
  renderSetupDaysGrid();
}

function renderSetupDaysGrid() {
  const container = document.getElementById("setupDaysGrid");
  document.getElementById("setupSelectedCount").textContent = setupDraftDays.filter(
    (d) => d.is_active
  ).length;

  container.innerHTML = setupDraftDays
    .map(
      (d, idx) => `
      <div class="day-card ${d.is_active ? "selected" : ""} ${d.is_weekend ? "weekend" : ""}" onclick="toggleSetupDay(${idx})">
        <div class="day-card-top">
          <div>
            <strong>${d.day_name}</strong>
            <div class="muted small">${d.exam_date}</div>
          </div>
          <input type="checkbox" ${d.is_active ? "checked" : ""} onclick="event.stopPropagation(); toggleSetupDay(${idx})" />
        </div>
        ${
          d.is_active
            ? `<input type="text" class="day-card-note" placeholder="المادة / الجلسة" value="${escapeAttr(d.subject_note)}"
                 onclick="event.stopPropagation()" oninput="setupDraftDays[${idx}].subject_note = this.value" />`
            : `<div class="muted small" style="margin-top:4px;">${d.is_weekend ? "عطلة" : "لا يوجد امتحان"}</div>`
        }
      </div>`
    )
    .join("");
}

function toggleSetupDay(idx) {
  setupDraftDays[idx].is_active = !setupDraftDays[idx].is_active;
  renderSetupDaysGrid();
}

function selectSetupDaysPreset(mode) {
  let toggleAlt = true;
  setupDraftDays.forEach((d) => {
    if (mode === "weekdays") d.is_active = !d.is_weekend;
    else if (mode === "all") d.is_active = true;
    else if (mode === "none") d.is_active = false;
    else if (mode === "alternate") {
      if (d.is_weekend) d.is_active = false;
      else {
        d.is_active = toggleAlt;
        toggleAlt = !toggleAlt;
      }
    }
  });
  renderSetupDaysGrid();
}

async function saveSetupAndGoMatrix() {
  const activeDays = setupDraftDays.filter((d) => d.is_active);
  if (!activeDays.length) {
    showToast("يرجى اختيار يوم امتحاني واحد على الأقل.", "warning");
    return;
  }
  const defaultTime = document.getElementById("setupExamTime").value.trim() || "09:00 صباحاً";
  try {
    const res = await apiFetch("/api/schedule/setup", {
      method: "POST",
      body: JSON.stringify({
        start_date: document.getElementById("setupStartDate").value,
        end_date: document.getElementById("setupEndDate").value,
        exam_time: defaultTime,
        days: activeDays.map((d) => ({
          exam_date: d.exam_date,
          exam_time: d.exam_time || defaultTime,
          subject_note: d.subject_note || "",
          is_active: true,
        })),
      }),
    });
    applyNewState(res.state);
    showToast(`تم حفظ الجدول (${activeDays.length} يوم امتحاني).`, "success");
    switchTab("matrix");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== EXAM DAY QUICK MODAL ==================== */
function openExamDayModal(dayId = null) {
  const d = dayId ? appState.exam_days.find((x) => x.id === dayId) : null;
  document.getElementById("examDayModalTitle").textContent = d
    ? "تعديل اليوم الامتحاني"
    : "إضافة يوم امتحاني جديد";
  document.getElementById("edmId").value = d ? d.id : "";
  document.getElementById("edmDate").value = d ? d.exam_date : "";
  document.getElementById("edmTime").value = d
    ? d.exam_time
    : appState.settings.exam_time || "09:00 صباحاً";
  document.getElementById("edmSubject").value = d ? d.subject_note : "";
  document.getElementById("edmDeleteBtn").classList.toggle("hidden", !d);
  openModal("examDayModal");
}

async function saveExamDayForm() {
  const id = document.getElementById("edmId").value;
  const payload = {
    exam_date: document.getElementById("edmDate").value,
    exam_time: document.getElementById("edmTime").value.trim() || "09:00 صباحاً",
    subject_note: document.getElementById("edmSubject").value.trim(),
  };
  if (!payload.exam_date) {
    showToast("يرجى اختيار التاريخ.", "warning");
    return;
  }
  try {
    const url = id ? `/api/exam-days/${id}` : "/api/exam-days";
    const method = id ? "PUT" : "POST";
    const res = await apiFetch(url, { method, body: JSON.stringify(payload) });
    closeModal("examDayModal");
    document.getElementById("setupStartDate").dataset.initialized = "";
    applyNewState(res.state);
    showToast(id ? "تم تعديل اليوم الامتحاني." : "تمت إضافة اليوم الامتحاني.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteExamDayFromModal() {
  const id = document.getElementById("edmId").value;
  if (!id || !confirm("هل تريد حذف هذا اليوم وجميع تكليفاته من المصفوفة؟")) return;
  try {
    const res = await apiFetch(`/api/exam-days/${id}`, { method: "DELETE" });
    closeModal("examDayModal");
    document.getElementById("setupStartDate").dataset.initialized = "";
    applyNewState(res.state);
    showToast("تم حذف اليوم الامتحاني.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== TAB: COMMITTEES & RANKS ==================== */
function renderCommitteesTab() {
  const s = appState.settings;
  document.getElementById("examCommDeduction").value = s.exam_committee_deduction ?? "1";
  document.getElementById("sciCommDeduction").value = s.scientific_committee_deduction ?? "1";

  document.getElementById("ranksTbody").innerHTML = appState.ranks
    .map(
      (r) => `
      <tr>
        <td><strong>${escapeHtml(r.name)}</strong></td>
        <td><span class="badge badge-blue">${escapeHtml(r.short_name)}</span></td>
        <td><strong>${r.default_quota}</strong> مراقبات</td>
        <td>${r.manager_priority}</td>
        <td>${r.can_be_manager ? '<span class="badge badge-green">نعم</span>' : '<span class="badge badge-gray">لا</span>'}</td>
        <td>
          <button class="btn btn-white btn-sm" onclick="openRankModal(${r.id})">تعديل</button>
          <button class="btn btn-discard btn-sm" onclick="deleteRank(${r.id})">حذف</button>
        </td>
      </tr>`
    )
    .join("");

  populateCommitteeAddCandidates();

  const examMembers = appState.proctors.filter((p) => p.is_exam_committee);
  const sciMembers = appState.proctors.filter((p) => p.is_scientific_committee);

  const renderMemberCard = (p, field, label) => `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 10px;border:1px solid var(--border);border-radius:8px;margin-bottom:6px;background:var(--surface-2);">
      <div>
        <strong>[${escapeHtml(p.code)}] ${escapeHtml(p.name)}</strong>
        <div class="small muted">${escapeHtml(p.rank_short)} • ${escapeHtml(p.department || "")}</div>
      </div>
      <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
        <span class="badge badge-purple" title="الرصيد الأساسي − الخصم = الفعلي">${p.base_quota} − ${p.committee_deduction} = ${p.effective_quota}</span>
        <button class="btn btn-discard btn-sm" title="إزالة من ${label} وإرجاع الحصة"
          onclick="quickToggleCommittee(${p.id}, '${field}', false)">✕ إزالة</button>
      </div>
    </div>`;

  document.getElementById("committeeMembersList").innerHTML = `
    <h4 style="font-size:13.5px;margin-bottom:8px;color:var(--navy);">🛡️ أعضاء اللجنة الامتحانية (${examMembers.length})</h4>
    ${
      examMembers.length
        ? examMembers.map((p) => renderMemberCard(p, "is_exam_committee", "اللجنة الامتحانية")).join("")
        : `<p class="muted small" style="margin-bottom:10px;">لا يوجد أعضاء مضافون للجنة الامتحانية حالياً — اختر تدريسي أعلاه لإضافته.</p>`
    }
    <h4 style="font-size:13.5px;margin:14px 0 8px;color:var(--navy);">🔬 أعضاء اللجنة العلمية (${sciMembers.length})</h4>
    ${
      sciMembers.length
        ? sciMembers.map((p) => renderMemberCard(p, "is_scientific_committee", "اللجنة العلمية")).join("")
        : `<p class="muted small">لا يوجد أعضاء مضافون للجنة العلمية حالياً.</p>`
    }
  `;
}

function populateCommitteeAddCandidates() {
  const targetSel = document.getElementById("commTargetSelect");
  const procSel = document.getElementById("commProctorSelect");
  if (!targetSel || !procSel || !appState) return;
  const field = targetSel.value;
  const candidates = appState.proctors.filter((p) => p.active && !p[field]);
  procSel.innerHTML = candidates.length
    ? candidates
        .map(
          (p) =>
            `<option value="${p.id}">[${escapeHtml(p.code)}] ${escapeHtml(p.name)} (${escapeHtml(p.rank_short)} — حصة حالية: ${p.effective_quota})</option>`
        )
        .join("")
    : `<option value="">جميع التدريسيين مضافون بالفعل</option>`;
}

async function addSelectedToCommittee() {
  const field = document.getElementById("commTargetSelect").value;
  const proctorId = Number(document.getElementById("commProctorSelect").value);
  if (!proctorId) {
    showToast("يرجى اختيار تدريسي لإضافته.", "warning");
    return;
  }
  await quickToggleCommittee(proctorId, field, true);
}

async function saveCommitteeSettings() {
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        exam_committee_deduction: document.getElementById("examCommDeduction").value || "0",
        scientific_committee_deduction: document.getElementById("sciCommDeduction").value || "0",
      }),
    });
    applyNewState(res.state);
    showToast("تم حفظ إعدادات الخصم وإعادة احتساب الحصص.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== TAB: PROCTORS & CODES ==================== */
function renderProctorsTab() {
  const rankFilter = document.getElementById("proctorRankFilter");
  const prevRank = rankFilter.value;
  rankFilter.innerHTML =
    `<option value="">كل الألقاب</option>` +
    appState.ranks.map((r) => `<option value="${r.id}">${escapeHtml(r.name)} (${escapeHtml(r.short_name)})</option>`).join("");
  rankFilter.value = prevRank;
  renderProctorsTable();
}

function renderProctorsTable() {
  const q = (document.getElementById("proctorSearchInput").value || "").trim().toLowerCase();
  const rankVal = document.getElementById("proctorRankFilter").value;
  const commVal = document.getElementById("proctorCommFilter").value;

  const filtered = appState.proctors.filter((p) => {
    if (
      q &&
      !p.name.toLowerCase().includes(q) &&
      !String(p.code).toLowerCase().includes(q) &&
      !(p.department || "").toLowerCase().includes(q)
    ) {
      return false;
    }
    if (rankVal && String(p.rank_id) !== rankVal) return false;
    if (commVal === "exam" && !p.is_exam_committee) return false;
    if (commVal === "scientific" && !p.is_scientific_committee) return false;
    if (commVal === "any" && !p.is_exam_committee && !p.is_scientific_committee) return false;
    return true;
  });

  document.getElementById("proctorsCountLabel").textContent = filtered.length;
  document.getElementById("proctorsTbody").innerHTML = filtered
    .map((p) => {
      const quotaInfo = p.is_custom_quota
        ? `<span class="badge badge-purple">مخصص: ${p.effective_quota}</span>`
        : p.committee_deduction > 0
        ? `<strong>${p.effective_quota}</strong> <span class="muted small">(${p.base_quota}−${p.committee_deduction})</span>`
        : `<strong>${p.effective_quota}</strong>`;

      const remBadge = p.over_quota
        ? `<span class="badge badge-red">تجاوز</span>`
        : p.remaining_quota === 0
        ? `<span class="badge badge-green">مكتمل</span>`
        : `<span class="badge badge-blue">${p.remaining_quota}</span>`;

      const accessHtml = !isFeatOn("feat_doctor_portal")
        ? `<span class="badge badge-gray">معطّل من الإعدادات</span>`
        : p.access_code
        ? `
          <div class="access-code-box">
            <span class="access-code-pill">${escapeHtml(p.access_code)}</span>
            <button class="tiny-btn" title="نسخ كود الدخول لإرساله للدكتور" onclick="copyText('${escapeJs(p.access_code)}')">📋</button>
            <button class="tiny-btn" title="توليد كود جديد" onclick="generateAccessCode(${p.id})">🔄</button>
            <button class="tiny-btn del" title="إلغاء الكود" onclick="revokeAccessCode(${p.id})">×</button>
          </div>`
        : `<button class="btn btn-white btn-sm" onclick="generateAccessCode(${p.id})">🔑 إنشاء كود</button>`;

      return `
        <tr>
          <td><span class="code-tag">[${escapeHtml(p.code)}]</span></td>
          <td>
            <strong>${escapeHtml(p.name)}</strong>
            <div class="muted small">
              ${escapeHtml(p.department || "—")} ${p.phone ? `• ${escapeHtml(p.phone)}` : ""}
              • <span style="font-weight:700;color:#1e3a8a;">${channelLabelAr(p.notify_channel || "both")}</span>
            </div>
          </td>
          <td><span class="badge badge-gray">${escapeHtml(p.rank_short)}</span></td>
          <td>${accessHtml}</td>
          <td>
            <label class="switch">
              <input type="checkbox" ${p.is_exam_committee ? "checked" : ""}
                onchange="quickToggleCommittee(${p.id}, 'is_exam_committee', this.checked)" />
              <span class="slider"></span>
            </label>
          </td>
          <td>
            <label class="switch">
              <input type="checkbox" ${p.is_scientific_committee ? "checked" : ""}
                onchange="quickToggleCommittee(${p.id}, 'is_scientific_committee', this.checked)" />
              <span class="slider"></span>
            </label>
          </td>
          <td>${quotaInfo}</td>
          <td>${p.assigned_count} / ${remBadge}</td>
          <td>
            <button class="btn btn-white btn-sm" onclick="openProctorModal(${p.id})">تعديل</button>
            <button class="btn btn-discard btn-sm" onclick="deleteProctor(${p.id})">حذف</button>
          </td>
        </tr>`;
    })
    .join("");
}

async function quickToggleCommittee(proctorId, field, value) {
  try {
    const res = await apiFetch(`/api/proctors/${proctorId}`, {
      method: "PUT",
      body: JSON.stringify({ [field]: value }),
    });
    applyNewState(res.state);
    showToast("تم تحديث عضوية اللجنة وتعديل الحصة تلقائياً.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== TAB: AUDIT LOG ==================== */
function renderAuditTab() {
  const tbody = document.getElementById("auditTbody");
  tbody.innerHTML = appState.audit_logs.length
    ? appState.audit_logs
        .map(
          (log) => `
          <tr>
            <td style="font-variant-numeric:tabular-nums;white-space:nowrap;">${escapeHtml(log.created_at)}</td>
            <td><span class="badge badge-gray">${escapeHtml(log.actor)}</span></td>
            <td><span class="badge badge-blue">${escapeHtml(log.action_type)}</span></td>
            <td>${escapeHtml(log.description)}</td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="4" style="text-align:center;padding:24px;" class="muted">لا توجد تعديلات مسجلة بعد.</td></tr>`;
}

/* ==================== TAB: SETTINGS, FEATURE FLAGS & HALLS ==================== */
function renderSettingsTab() {
  const s = appState.settings;
  document.getElementById("setUniAr").value = s.university_name || "";
  document.getElementById("setUniEn").value = s.university_name_en || "";
  document.getElementById("setCollegeName").value = s.college_name || "";
  document.getElementById("setExamTitle").value = s.exam_title || "";

  // Render Admin Feature Flags ON/OFF grid
  const ffGrid = document.getElementById("featureFlagsGrid");
  if (ffGrid) {
    ffGrid.innerHTML = FEATURE_CATALOG.map((item) => {
      const enabled = isFeatOn(item.key);
      return `
        <div class="feature-flag-card ${enabled ? "is-on" : "is-off"}">
          <div class="ff-info">
            <div class="ff-icon">${item.icon}</div>
            <div>
              <div class="ff-title">
                <span>${item.title}</span>
                <span class="badge ${enabled ? "badge-green" : "badge-gray"}">${enabled ? "مفعّل" : "متوقف"}</span>
              </div>
              <div class="ff-desc">${item.desc}</div>
            </div>
          </div>
          <label class="switch" title="${enabled ? "إطفاء الخيار" : "تشغيل الخيار"}">
            <input type="checkbox" ${enabled ? "checked" : ""}
              onchange="toggleFeatureFlag('${item.key}', this.checked, '${escapeJs(item.title)}')" />
            <span class="slider"></span>
          </label>
        </div>`;
    }).join("");
  }

  // Render Multi-Admin Accounts Table (Option 6A)
  const canManageAdmins = Boolean(appState.auth && appState.auth.can_manage_admins);
  const addAdminBtn = document.getElementById("btnAddAdminUser");
  if (addAdminBtn) addAdminBtn.classList.toggle("hidden", !canManageAdmins);
  const resetCard = document.getElementById("systemResetCard");
  if (resetCard) resetCard.classList.toggle("hidden", !canManageAdmins);

  const adminsTbody = document.getElementById("adminsTbody");
  if (adminsTbody && appState.admins) {
    adminsTbody.innerHTML = appState.admins
      .map(
        (adm) => `
        <tr>
          <td>
            <strong>${escapeHtml(adm.username)}</strong>
            <div class="muted small">${escapeHtml(adm.full_name || "")}</div>
          </td>
          <td><span class="badge badge-blue">${escapeHtml(adm.role_label || "")}</span></td>
          <td><span class="badge ${adm.active ? "badge-green" : "badge-gray"}">${adm.active ? "فعّال" : "معطّل"}</span></td>
          <td>
            ${
              canManageAdmins
                ? `<button class="btn btn-white btn-sm" onclick="openAdminModal(${adm.id})">🔑 تعديل / كلمة المرور</button>
                   <button class="btn btn-discard btn-sm" onclick="deleteAdminUser(${adm.id})">حذف</button>`
                : `<span class="muted small">للقراءة فقط</span>`
            }
          </td>
        </tr>`
      )
      .join("");
  }

  document.getElementById("hallsGrid").innerHTML = appState.halls
    .map(
      (h) => `
      <div class="hall-card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;">
          <div>
            <strong>${escapeHtml(h.name)}</strong>
            <div class="muted small">${escapeHtml(h.department || "عام")} • ${escapeHtml(h.location || "")}</div>
          </div>
          <span class="badge ${h.active ? "badge-green" : "badge-gray"}">${h.active ? "فعّالة" : "معطلة"}</span>
        </div>
        <div>
          <span class="badge badge-green">1 مدير</span>
          <span class="badge badge-blue">${h.default_proctors} مراقب</span>
        </div>
        <div class="btn-group-sm" style="margin-top:4px;">
          <button class="btn btn-white btn-sm" onclick="openHallModal(${h.id})">تعديل</button>
          <button class="btn btn-discard btn-sm" onclick="deleteHall(${h.id})">حذف</button>
        </div>
      </div>`
    )
    .join("");
}

async function toggleFeatureFlag(key, enabled, title) {
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ [key]: enabled ? "1" : "0" }),
    });
    applyNewState(res.state);
    showToast(`${enabled ? "✅ تم تشغيل" : "⛔ تم إطفاء"}: ${title}`, enabled ? "success" : "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function setAllFeatures(enabled) {
  const payload = {};
  FEATURE_CATALOG.forEach((f) => (payload[f.key] = enabled ? "1" : "0"));
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    applyNewState(res.state);
    showToast("تم تشغيل جميع خيارات وميزات النظام بنجاح.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function setMinimalFeatures() {
  const minimalOn = new Set([
    "feat_auto_distribute",
    "feat_hall_swap",
    "feat_committee_deduction",
    "feat_excel_export",
    "feat_print_pdf",
  ]);
  const payload = {};
  FEATURE_CATALOG.forEach((f) => (payload[f.key] = minimalOn.has(f.key) ? "1" : "0"));
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    applyNewState(res.state);
    showToast("تم تفعيل الوضع المبسط (إطفاء الخيارات الإضافية وإبقاء الأساسيات).", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function saveGeneralSettings() {
  try {
    const res = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        university_name: document.getElementById("setUniAr").value.trim(),
        university_name_en: document.getElementById("setUniEn").value.trim(),
        college_name: document.getElementById("setCollegeName").value.trim(),
        exam_title: document.getElementById("setExamTitle").value.trim(),
      }),
    });
    applyNewState(res.state);
    showToast("تم حفظ إعدادات النظام بنجاح.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== CRUD MODALS (PROCTOR / RANK / HALL) ==================== */
function openProctorModal(proctorId = null) {
  const rankSel = document.getElementById("pmRankId");
  rankSel.innerHTML = appState.ranks
    .map((r) => `<option value="${r.id}">${escapeHtml(r.name)} (${escapeHtml(r.short_name)}) — حصة ${r.default_quota}</option>`)
    .join("");

  const p = proctorId ? appState.proctors.find((x) => x.id === proctorId) : null;
  document.getElementById("proctorModalTitle").textContent = p ? "تعديل بيانات التدريسي" : "إضافة تدريسي جديد";
  document.getElementById("pmId").value = p ? p.id : "";
  document.getElementById("pmCode").value = p ? p.code : "";
  document.getElementById("pmName").value = p ? p.name : "";
  document.getElementById("pmDepartment").value = p ? p.department : "";
  document.getElementById("pmPhone").value = p ? p.phone : "";
  const chSel = document.getElementById("pmNotifyChannel");
  if (chSel) chSel.value = p ? (p.notify_channel || "both") : "both";
  rankSel.value = p ? p.rank_id : appState.ranks[0]?.id || "";
  document.getElementById("pmCustomQuota").value = p && p.custom_quota !== null ? p.custom_quota : "";
  document.getElementById("pmExamComm").checked = p ? p.is_exam_committee : false;
  document.getElementById("pmSciComm").checked = p ? p.is_scientific_committee : false;
  document.getElementById("pmActive").checked = p ? p.active : true;

  const selectedUnavail = new Set(p ? p.unavailable_dates : []);
  const activeDays = appState.exam_days.filter((d) => d.is_active);
  document.getElementById("pmUnavailableDays").innerHTML = activeDays.length
    ? activeDays
        .map(
          (d) => `
          <span class="unavail-chip ${selectedUnavail.has(d.exam_date) ? "active" : ""}"
                data-date="${d.exam_date}" onclick="this.classList.toggle('active')">
            ${d.day_name} ${d.short_date}
          </span>`
        )
        .join("")
    : `<span class="muted small">لا توجد أيام امتحانية بعد.</span>`;

  updateProctorModalQuotaPreview();
  openModal("proctorModal");
}

function updateProctorModalQuotaPreview() {
  const rankId = Number(document.getElementById("pmRankId").value);
  const rank = appState.ranks.find((r) => r.id === rankId);
  const base = rank ? rank.default_quota : 0;
  const customVal = document.getElementById("pmCustomQuota").value;
  const isExam = document.getElementById("pmExamComm").checked;
  const isSci = document.getElementById("pmSciComm").checked;
  const examDed = Number(appState.settings.exam_committee_deduction || 0);
  const sciDed = Number(appState.settings.scientific_committee_deduction || 0);

  let text;
  if (customVal !== "") {
    text = `الحصة اليدوية المخصصة: ${Math.max(0, Number(customVal))} مراقبات`;
  } else {
    const ded = (isExam ? examDed : 0) + (isSci ? sciDed : 0);
    const eff = Math.max(0, base - ded);
    text =
      ded > 0
        ? `الحصة الفعلية المحسوبة: ${eff} مراقبات (الأساسي ${base} − خصم اللجان ${ded})`
        : `الحصة الفعلية المحسوبة: ${eff} مراقبات`;
  }
  document.getElementById("pmQuotaPreview").textContent = text;
}

async function saveProctorForm() {
  const id = document.getElementById("pmId").value;
  const name = document.getElementById("pmName").value.trim();
  if (!name) {
    showToast("يرجى إدخال اسم التدريسي.", "warning");
    return;
  }
  const unavailDates = Array.from(
    document.querySelectorAll("#pmUnavailableDays .unavail-chip.active")
  ).map((el) => el.dataset.date);
  const customVal = document.getElementById("pmCustomQuota").value;

  const payload = {
    code: document.getElementById("pmCode").value.trim(),
    name,
    department: document.getElementById("pmDepartment").value.trim(),
    phone: document.getElementById("pmPhone").value.trim(),
    notify_channel: document.getElementById("pmNotifyChannel")?.value || "both",
    rank_id: Number(document.getElementById("pmRankId").value),
    custom_quota: customVal === "" ? null : Number(customVal),
    is_exam_committee: document.getElementById("pmExamComm").checked,
    is_scientific_committee: document.getElementById("pmSciComm").checked,
    active: document.getElementById("pmActive").checked,
    unavailable_dates: unavailDates,
  };
  try {
    const res = await apiFetch(id ? `/api/proctors/${id}` : "/api/proctors", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    closeModal("proctorModal");
    applyNewState(res.state);
    showToast(id ? "تم تحديث بيانات التدريسي." : "تمت إضافة التدريسي بنجاح.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteProctor(id) {
  if (!confirm("هل تريد حذف هذا التدريسي؟")) return;
  try {
    const res = await apiFetch(`/api/proctors/${id}`, { method: "DELETE" });
    applyNewState(res.state);
    showToast("تم حذف التدريسي.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openRankModal(rankId = null) {
  const r = rankId ? appState.ranks.find((x) => x.id === rankId) : null;
  document.getElementById("rankModalTitle").textContent = r ? "تعديل اللقب العلمي" : "إضافة لقب علمي";
  document.getElementById("rmId").value = r ? r.id : "";
  document.getElementById("rmName").value = r ? r.name : "";
  document.getElementById("rmShortName").value = r ? r.short_name : "";
  document.getElementById("rmQuota").value = r ? r.default_quota : 5;
  document.getElementById("rmPriority").value = r ? r.manager_priority : 3;
  document.getElementById("rmCanManager").checked = r ? Boolean(r.can_be_manager) : true;
  openModal("rankModal");
}

async function saveRankForm() {
  const id = document.getElementById("rmId").value;
  const payload = {
    name: document.getElementById("rmName").value.trim(),
    short_name: document.getElementById("rmShortName").value.trim(),
    default_quota: Number(document.getElementById("rmQuota").value || 0),
    manager_priority: Number(document.getElementById("rmPriority").value || 3),
    can_be_manager: document.getElementById("rmCanManager").checked,
  };
  try {
    const res = await apiFetch(id ? `/api/ranks/${id}` : "/api/ranks", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    closeModal("rankModal");
    applyNewState(res.state);
    showToast("تم حفظ اللقب العلمي.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteRank(id) {
  if (!confirm("هل تريد حذف هذا اللقب العلمي؟")) return;
  try {
    const res = await apiFetch(`/api/ranks/${id}`, { method: "DELETE" });
    applyNewState(res.state);
    showToast("تم حذف اللقب.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openHallModal(hallId = null) {
  const h = hallId ? appState.halls.find((x) => x.id === hallId) : null;
  document.getElementById("hallModalTitle").textContent = h ? "تعديل القاعة" : "إضافة قاعة امتحانية";
  document.getElementById("hmId").value = h ? h.id : "";
  document.getElementById("hmName").value = h ? h.name : "";
  document.getElementById("hmDepartment").value = h ? h.department : "البرمجيات";
  document.getElementById("hmLocation").value = h ? h.location : "";
  document.getElementById("hmDefaultProctors").value = h ? h.default_proctors : 2;
  document.getElementById("hmActive").checked = h ? h.active : true;
  openModal("hallModal");
}

async function saveHallForm() {
  const id = document.getElementById("hmId").value;
  const payload = {
    name: document.getElementById("hmName").value.trim(),
    department: document.getElementById("hmDepartment").value.trim(),
    location: document.getElementById("hmLocation").value.trim(),
    default_proctors: Number(document.getElementById("hmDefaultProctors").value || 0),
    active: document.getElementById("hmActive").checked,
  };
  try {
    const res = await apiFetch(id ? `/api/halls/${id}` : "/api/halls", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    closeModal("hallModal");
    applyNewState(res.state);
    showToast("تم حفظ بيانات القاعة.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteHall(id) {
  if (!confirm("هل تريد حذف هذه القاعة؟")) return;
  try {
    const res = await apiFetch(`/api/halls/${id}`, { method: "DELETE" });
    applyNewState(res.state);
    showToast("تم حذف القاعة.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== ACCESS CODES (ADMIN ONLY) ==================== */
async function generateAccessCode(proctorId) {
  try {
    const res = await apiFetch(`/api/proctors/${proctorId}/generate-code`, { method: "POST" });
    applyNewState(res.state);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function revokeAccessCode(proctorId) {
  if (!confirm("هل تريد إلغاء كود الدخول لهذا التدريسي؟ لن يتمكن من تسجيل الدخول حتى تنشئ له كوداً جديداً.")) return;
  try {
    const res = await apiFetch(`/api/proctors/${proctorId}/access-code`, { method: "DELETE" });
    applyNewState(res.state);
    showToast("تم إلغاء كود الدخول.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function generateAllAccessCodes(regenerate = false) {
  try {
    const res = await apiFetch("/api/proctors/generate-all-codes", {
      method: "POST",
      body: JSON.stringify({ regenerate }),
    });
    applyNewState(res.state);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== DUAL LOGIN & DOCTOR PORTAL ==================== */
function openLoginScreen(defaultTab = "doctor", allowCancel = true) {
  switchLoginTab(defaultTab);
  document.getElementById("loginDoctorCode").value = "";
  const cancelBtn = document.getElementById("loginCancelBtn");
  cancelBtn.classList.toggle("hidden", !(allowCancel && currentAuthRole === "admin"));
  document.getElementById("loginModal").classList.remove("hidden");
}

function closeLoginOverlay() {
  document.getElementById("loginModal").classList.add("hidden");
}

function switchLoginTab(tab) {
  const isDoc = tab === "doctor";
  document.getElementById("loginTabDoctor").classList.toggle("active", isDoc);
  document.getElementById("loginTabAdmin").classList.toggle("active", !isDoc);
  document.getElementById("loginFormDoctor").classList.toggle("hidden", !isDoc);
  document.getElementById("loginFormAdmin").classList.toggle("hidden", isDoc);
}

/* ==================== EXCEL IMPORT (OPTION 2) ==================== */
async function uploadProctorsExcel() {
  const fileInput = document.getElementById("importExcelFile");
  if (!fileInput || !fileInput.files || !fileInput.files.length) {
    showToast("يرجى اختيار ملف Excel (.xlsx) أولاً.", "warning");
    return;
  }
  const formData = new FormData();
  formData.append("file", fileInput.files[0]);

  try {
    const res = await fetch("/api/import/proctors", {
      method: "POST",
      headers: csrfToken ? { "X-CSRF-Token": csrfToken } : {},
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "فشل الاستيراد");
    fileInput.value = "";
    closeModal("importExcelModal");
    applyNewState(data.state);
    showToast(data.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==================== MULTI-ADMIN & BACKUP/RESTORE (OPTION 6) ==================== */
function openAdminModal(adminId = null) {
  const adm = adminId && appState.admins ? appState.admins.find((x) => x.id === adminId) : null;
  document.getElementById("adminModalTitle").textContent = adm
    ? `تعديل الحساب (${adm.username})`
    : "إضافة حساب أدمن جديد";
  document.getElementById("amId").value = adm ? adm.id : "";
  const userEl = document.getElementById("amUsername");
  userEl.value = adm ? adm.username : "";
  userEl.disabled = Boolean(adm);
  document.getElementById("amFullName").value = adm ? adm.full_name : "";
  document.getElementById("amRoleLabel").value = adm ? adm.role_label : "مساعد أدمن";
  document.getElementById("amPassword").value = "";
  document.getElementById("amPassLabel").textContent = adm
    ? "كلمة مرور جديدة (اتركها فارغة للإبقاء على الحالية)"
    : "كلمة المرور *";
  openModal("adminUserModal");
}

async function saveAdminUserForm() {
  const id = document.getElementById("amId").value;
  const payload = {
    username: document.getElementById("amUsername").value.trim(),
    full_name: document.getElementById("amFullName").value.trim(),
    role_label: document.getElementById("amRoleLabel").value.trim() || "مساعد أدمن",
    password: document.getElementById("amPassword").value.trim(),
  };
  try {
    const res = await apiFetch(id ? `/api/admins/${id}` : "/api/admins", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    closeModal("adminUserModal");
    applyNewState(res.state);
    showToast(res.message || "تم حفظ الحساب.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function deleteAdminUser(id) {
  if (!confirm("هل تريد حذف حساب الأدمن هذا؟")) return;
  try {
    const res = await apiFetch(`/api/admins/${id}`, { method: "DELETE" });
    applyNewState(res.state);
    showToast(res.message || "تم حذف الحساب.", "info");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openResetCycleModal() {
  const input = document.getElementById("rcConfirmInput");
  if (input) input.value = "";
  const kh = document.getElementById("rcKeepHalls");
  const kd = document.getElementById("rcKeepDays");
  if (kh) kh.checked = true;
  if (kd) kd.checked = false;
  openModal("resetCycleModal");
}

async function submitSystemResetCycle() {
  const confirmText = (document.getElementById("rcConfirmInput")?.value || "").trim();
  if (confirmText !== "تصفير") {
    showToast("يرجى كتابة كلمة (تصفير) في خانة التأكيد أولاً.", "warning");
    return;
  }
  const keep_halls = Boolean(document.getElementById("rcKeepHalls")?.checked);
  const keep_exam_days = Boolean(document.getElementById("rcKeepDays")?.checked);

  try {
    const res = await apiFetch("/api/system/reset-cycle", {
      method: "POST",
      body: JSON.stringify({
        confirm_text: confirmText,
        keep_halls,
        keep_exam_days,
      }),
    });
    closeModal("resetCycleModal");
    const setupStart = document.getElementById("setupStartDate");
    if (setupStart) setupStart.dataset.initialized = "";
    applyNewState(res.state);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function uploadRestoreBackup() {
  const fileInput = document.getElementById("restoreDbFile");
  if (!fileInput || !fileInput.files || !fileInput.files.length) {
    showToast("يرجى اختيار ملف النسخة الاحتياطية (.db) أولاً.", "warning");
    return;
  }
  if (!confirm("تحذير: ستقوم استعادة النسخة الاحتياطية باستبدال البيانات الحالية. هل تريد المتابعة؟")) return;

  const formData = new FormData();
  formData.append("file", fileInput.files[0]);
  try {
    const res = await fetch("/api/backup/restore", {
      method: "POST",
      headers: csrfToken ? { "X-CSRF-Token": csrfToken } : {},
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "فشلت الاستعادة");
    fileInput.value = "";
    applyNewState(data.state);
    showToast(data.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function triggerLoginLogoEvent() {
  const wrap = document.getElementById("loginLogoWrap");
  if (!wrap) return;
  wrap.classList.remove("logo-login-pulse");
  void wrap.offsetWidth;
  wrap.classList.add("logo-login-pulse");
}

async function handleAdminLogin() {
  const username = document.getElementById("loginUser").value.trim();
  const password = document.getElementById("loginPass").value.trim();
  const remember = document.getElementById("rememberAdmin") ? document.getElementById("rememberAdmin").checked : true;
  if (!username || !password) {
    showToast("يرجى إدخال اسم المستخدم وكلمة المرور.", "warning");
    return;
  }
  triggerLoginLogoEvent();
  try {
    const res = await apiFetch("/api/auth/admin-login", {
      method: "POST",
      body: JSON.stringify({ username, password, remember }),
    });
    currentAuthRole = "admin";
    stopDoctorNotificationPolling();
    if (isFeatOn("feat_splash_intro")) {
      replayAthenaSplash();
    }
    document.getElementById("loginModal").classList.add("hidden");
    document.getElementById("doctorPortal").classList.add("hidden");
    document.getElementById("adminAppShell").classList.remove("hidden");
    applyNewState(res.state);
    switchTab("matrix");
    showToast(`مرحباً بك (${res.state.auth?.full_name || username}).`, "success");
    maybeStartFirstTimeTour("admin");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function handleDoctorLogin() {
  const code = document.getElementById("loginDoctorCode").value.trim().toUpperCase();
  const remember = document.getElementById("rememberDoctor") ? document.getElementById("rememberDoctor").checked : true;
  if (!code) {
    showToast("يرجى إدخال كود الدخول أولاً.", "warning");
    return;
  }
  triggerLoginLogoEvent();
  try {
    const res = await apiFetch("/api/auth/doctor-login", {
      method: "POST",
      body: JSON.stringify({ access_code: code, remember }),
    });
    if (remember) {
      localStorage.setItem(SAVED_DOCTOR_CODE_KEY, code);
    } else {
      localStorage.removeItem(SAVED_DOCTOR_CODE_KEY);
    }
    currentAuthRole = "doctor";
    if (isFeatOn("feat_splash_intro")) {
      replayAthenaSplash();
    }
    document.getElementById("loginModal").classList.add("hidden");
    document.getElementById("adminAppShell").classList.add("hidden");
    renderDoctorPortal(res.doctor);
    document.getElementById("doctorPortal").classList.remove("hidden");
    startDoctorNotificationPolling();
    showToast(`أهلاً بك ${res.doctor.profile.name}`, "success");
    maybeStartFirstTimeTour("doctor");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function logoutCurrentUser() {
  localStorage.removeItem(SAVED_DOCTOR_CODE_KEY);
  stopDoctorNotificationPolling();
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch (_) {}
  currentAuthRole = "guest";
  currentDoctorData = null;
  document.getElementById("adminAppShell").classList.add("hidden");
  document.getElementById("doctorPortal").classList.add("hidden");
  openLoginScreen(isFeatOn("feat_doctor_portal") ? "doctor" : "admin", false);
}

function renderDoctorPortal(data) {
  currentDoctorData = data;
  const p = data.profile;
  const s = data.settings;
  const sched = data.schedule || [];

  document.getElementById("dpUniTitle").textContent = `${s.university_name} — بوابة التدريسي`;
  document.getElementById("dpCollegeSubtitle").textContent = `${s.college_name} | ${s.semester}`;
  document.getElementById("dpCodeBadge").textContent = `[${p.code}]`;
  document.getElementById("dpAccessCodeBadge").textContent = `كود الدخول: ${p.access_code || "—"}`;
  document.getElementById("dpRankBadge").textContent = `${p.rank_name} (${p.rank_short})`;
  document.getElementById("dpDoctorName").textContent = p.name;

  updateDoctorChannelButtonsUI(p.notify_channel || "both");

  const commNotes = [];
  if (p.is_exam_committee) commNotes.push("عضو اللجنة الامتحانية");
  if (p.is_scientific_committee) commNotes.push("عضو اللجنة العلمية");
  document.getElementById("dpDoctorMeta").textContent =
    `القسم: ${p.department || "—"}` + (commNotes.length ? ` • ${commNotes.join(" + ")}` : "");

  document.getElementById("dpAssignedNum").textContent = p.assigned_count;
  document.getElementById("dpQuotaNum").textContent = p.effective_quota;
  document.getElementById("dpRemNum").textContent = p.remaining_quota;
  document.getElementById("dpMgrNum").textContent = p.manager_count;

  renderDoctorNotifications(data.notifications || [], data.unread_notifications || 0);
  updateDoctorPushButtonsUI(Boolean(data.push_subscribed));
  updatePwaInstallUI();

  const cont = document.getElementById("dpScheduleContainer");
  if (!sched.length) {
    cont.innerHTML = `
      <div style="text-align:center;padding:28px;color:#64748b;">
        <strong>لا توجد مراقبات مسندة لك حالياً في الجدول.</strong>
      </div>`;
    return;
  }

  cont.innerHTML = sched
    .map((item) => {
      const colHtml = item.colleagues.length
        ? item.colleagues
            .map((c) => `[${escapeHtml(c.code)}] ${escapeHtml(c.name)} (${escapeHtml(c.role_ar)})`)
            .join("  •  ")
        : "لا يوجد زملاء آخرون مسجلون بعد";

      return `
        <div class="dp-schedule-card">
          <div>
            <div style="font-size:15px;font-weight:800;color:var(--navy);">📅 ${escapeHtml(item.day_name)} ${escapeHtml(item.short_date)}</div>
            <div class="muted small">${escapeHtml(item.exam_date)}</div>
            <div style="font-size:12.5px;font-weight:700;color:#475569;margin-top:3px;">🕒 ${escapeHtml(item.exam_time)}</div>
            ${item.subject_note ? `<div style="font-size:12.5px;font-weight:700;color:var(--blue-bright);margin-top:2px;">📖 ${escapeHtml(item.subject_note)}</div>` : ""}
          </div>
          <div>
            <div class="dp-hall-highlight">🚪 ${escapeHtml(item.hall_name)}</div>
            ${item.hall_location ? `<div class="small muted" style="margin-top:4px;">📍 الموقع: ${escapeHtml(item.hall_location)}</div>` : ""}
            <div class="dp-colleagues">👥 الزملاء في القاعة: ${colHtml}</div>
          </div>
          <div>
            <span class="badge ${item.role === "manager" ? "badge-green" : "badge-blue"}" style="font-size:13px;padding:5px 12px;">
              ${item.role === "manager" ? "⭐ مدير القاعة" : "👤 مراقب"}
            </span>
          </div>
        </div>`;
    })
    .join("");
}

/* ==================== HELPERS ==================== */
function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}
function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}
function closeModalOnBackdrop(e, id) {
  if (e.target.id === id) closeModal(id);
}
function showToast(msg, type = "info") {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}
function formatIsoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
function escapeAttr(str) {
  return escapeHtml(str);
}
function escapeJs(str) {
  return String(str ?? "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
}

/* ==================== DOCTOR 3-DOTS MENU & CHANNEL PICKER ==================== */
function toggleDoctorMenu(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById("dpActionsDropdown");
  const btn = document.getElementById("dpMenuTriggerBtn");
  if (!menu) return;
  const willOpen = menu.classList.contains("hidden");
  menu.classList.toggle("hidden");
  if (willOpen && btn) {
    const rect = btn.getBoundingClientRect();
    const vw = window.innerWidth;
    const menuW = Math.min(260, vw - 24);
    let leftPos = rect.left;
    if (leftPos + menuW > vw - 12) {
      leftPos = vw - menuW - 12;
    }
    if (leftPos < 12) {
      leftPos = 12;
    }
    menu.style.top = `${Math.round(rect.bottom + 8)}px`;
    menu.style.left = `${Math.round(leftPos)}px`;
    menu.style.right = "auto";
  }
}

function closeDoctorMenu() {
  const menu = document.getElementById("dpActionsDropdown");
  if (menu) menu.classList.add("hidden");
}

document.addEventListener("click", (e) => {
  const wrap = document.querySelector(".dp-menu-wrap");
  if (wrap && !wrap.contains(e.target)) {
    closeDoctorMenu();
  }
});

function updateDoctorChannelButtonsUI(channel) {
  const ch = channel || "both";
  document.querySelectorAll("#dpChannelPicker .dp-channel-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.channel === ch);
  });
  const badge = document.getElementById("dpActiveChannelBadge");
  if (badge) {
    badge.textContent = channelLabelAr(ch);
  }
}

async function selectDoctorNotifyChannel(channel) {
  updateDoctorChannelButtonsUI(channel);
  try {
    const res = await apiFetch("/api/doctor/me/contact", {
      method: "PUT",
      body: JSON.stringify({ notify_channel: channel }),
    });
    renderDoctorPortal(res.doctor);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message, "error");
    if (currentDoctorData?.profile) {
      updateDoctorChannelButtonsUI(currentDoctorData.profile.notify_channel || "both");
    }
  }
}

/* ==================== PWA INSTALL & SERVICE WORKER ==================== */
function isRunningStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    window.navigator.standalone === true
  );
}

function isIosDevice() {
  return /iphone|ipad|ipod/i.test(navigator.userAgent || "") ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

function isInAppBrowser() {
  const ua = navigator.userAgent || "";
  return /FBAN|FBAV|Instagram|Telegram|WhatsApp|Line\/|Snapchat|TikTok|; wv\)/i.test(ua);
}

function initPwaAndServiceWorker() {
  // Pick up early captured beforeinstallprompt event from <head>
  if (window.__deferredPwaPrompt) {
    deferredInstallPrompt = window.__deferredPwaPrompt;
  }

  window.__onPwaPromptReady = (e) => {
    deferredInstallPrompt = e;
    updatePwaInstallUI();
  };

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        swRegistration = reg;
      })
      .catch(() => {});
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    window.__deferredPwaPrompt = e;
    updatePwaInstallUI();
  });

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    window.__deferredPwaPrompt = null;
    updatePwaInstallUI();
    showToast("✅ تم تثبيت التطبيق على الشاشة الرئيسية بنجاح!", "success");
  });

  updatePwaInstallUI();
}

function updatePwaInstallUI() {
  const installed = isRunningStandalone();
  const pushOn = Boolean(currentDoctorData && currentDoctorData.push_subscribed);

  const loginInstallBtn = document.getElementById("loginInstallPwaBtn");
  const adminInstallBtn = document.getElementById("adminInstallPwaBtn");
  const dpInstallBtn = document.getElementById("dpInstallPwaBtn");
  const dpBannerInstallBtn = document.getElementById("dpBannerInstallBtn");
  const dpBanner = document.getElementById("dpMobileQuickBanner");

  if (loginInstallBtn) loginInstallBtn.classList.toggle("hidden", installed);
  if (adminInstallBtn) adminInstallBtn.classList.toggle("hidden", installed);
  if (dpInstallBtn) dpInstallBtn.classList.toggle("hidden", installed);
  if (dpBannerInstallBtn) dpBannerInstallBtn.classList.toggle("hidden", installed);
  if (dpBanner) dpBanner.classList.toggle("hidden", installed && pushOn);
}

async function triggerPwaInstall() {
  if (isRunningStandalone()) {
    showToast("التطبيق مثبّت بالفعل على الشاشة الرئيسية!", "info");
    return;
  }

  const promptEvent = deferredInstallPrompt || window.__deferredPwaPrompt;
  if (promptEvent) {
    try {
      promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice && choice.outcome === "accepted") {
        deferredInstallPrompt = null;
        window.__deferredPwaPrompt = null;
        updatePwaInstallUI();
      }
      return;
    } catch (_) {
      deferredInstallPrompt = null;
      window.__deferredPwaPrompt = null;
    }
  }

  // Show clear Arabic guide modal (In-App Browser / iPhone Safari / Android Chrome fallback)
  const guideBody = document.getElementById("pwaInstallGuideBody");
  if (guideBody) {
    const pageUrl = window.location.origin;
    if (isInAppBrowser()) {
      guideBody.innerHTML = `
        <div class="pwa-guide-steps">
          <p style="font-weight:800;color:#b45309;margin-bottom:8px;">⚠️ أنت فاتح الرابط من داخل متصفح واتساب / تيليجرام / فيسبوك</p>
          <p style="margin-bottom:10px;">المتصفح الداخلي لا يدعم التثبيت على الشاشة الرئيسية — افتحه بالمتصفح الأصلي أولاً:</p>
          <ol style="padding-right:20px;line-height:1.9;">
            <li>اضغط على النقاط الثلاث <strong>(⋮)</strong> أو أيقونة المتصفح بالأعلى/الأسفل.</li>
            <li>اختر <strong>فتح في Chrome</strong> (للأندرويد) أو <strong>فتح في Safari</strong> (للآيفون).</li>
            <li>بعدها اضغط زر <strong>«📲 تثبيت على الشاشة الرئيسية»</strong> وسيتثبّت فوراً!</li>
          </ol>
          <button type="button" class="btn btn-primary-bright btn-sm" style="width:100%;margin-top:10px;" onclick="copyText('${escapeJs(pageUrl)}')">
            📋 نسخ رابط النظام لفتحه في Chrome / Safari
          </button>
        </div>`;
    } else if (isIosDevice()) {
      guideBody.innerHTML = `
        <div class="pwa-guide-steps">
          <p style="font-weight:700;margin-bottom:10px;">لتثبيت النظام كتطبيق على الآيفون (Safari):</p>
          <ol style="padding-right:20px;line-height:1.9;">
            <li>تأكد إنك فاتح الموقع في متصفح <strong>Safari</strong> (مو كروم أو واتساب).</li>
            <li>اضغط على زر <strong>المشاركة (⬆️ Share)</strong> أسفل الشاشة.</li>
            <li>مرّر للأسفل واختر <strong>إضافة إلى الشاشة الرئيسية (Add to Home Screen) ➕</strong>.</li>
            <li>اضغط <strong>إضافة (Add)</strong> — سيظهر التطبيق بأيقونته مباشرة على شاشتك الرئيسية!</li>
          </ol>
        </div>`;
    } else {
      guideBody.innerHTML = `
        <div class="pwa-guide-steps">
          <p style="font-weight:700;margin-bottom:10px;">لتثبيت النظام كتطبيق على الموبايل (Android / Chrome):</p>
          <ol style="padding-right:20px;line-height:1.9;">
            <li>تأكد إنك فاتح الرابط في متصفح <strong>Google Chrome</strong> (وليس متصفح واتساب أو التصفح المتخفي Incognito).</li>
            <li>اضغط على قائمة المتصفح <strong>(⋮)</strong> أعلى الشاشة.</li>
            <li>اختر <strong>تثبيت التطبيق (Install app)</strong> أو <strong>إضافة إلى الشاشة الرئيسية (Add to Home screen)</strong>.</li>
            <li>اضغط <strong>تثبيت / إضافة</strong> — سيظهر كأيقونة تطبيق مستقل على شاشة موبايلك!</li>
          </ol>
          <p class="muted small" style="margin-top:10px;">💡 إذا كنت تستخدم <strong>التصفح المتخفي (Incognito)</strong> أو <strong>Samsung/Firefox</strong>، افتح الرابط بـ Chrome العادي حتى يظهر التثبيت الفوري بضغطة زر.</p>
        </div>`;
    }
  }
  openModal("pwaInstallGuideModal");
}

/* ==================== DOCTOR INBOX & MOBILE PUSH NOTIFICATIONS ==================== */
function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

function updateDoctorPushButtonsUI(isSubscribed) {
  const labelEl = document.getElementById("dpPushToggleLabel");
  if (labelEl) {
    labelEl.textContent = isSubscribed ? "إيقاف إشعارات الموبايل (مفعّلة ✅)" : "تفعيل إشعارات الموبايل";
  }
  updatePwaInstallUI();
}

async function toggleDoctorPushSubscription() {
  if (!currentDoctorData) return;

  // Unsubscribe flow
  if (currentDoctorData.push_subscribed) {
    if (!confirm("هل تريد إيقاف إشعارات الموبايل الفورية على هذا الجهاز؟")) return;
    try {
      let endpoint = "";
      if (swRegistration && swRegistration.pushManager) {
        const sub = await swRegistration.pushManager.getSubscription();
        if (sub) {
          endpoint = sub.endpoint;
          await sub.unsubscribe();
        }
      }
      const res = await apiFetch("/api/doctor/push/unsubscribe", {
        method: "POST",
        body: JSON.stringify({ endpoint }),
      });
      renderDoctorPortal(res.doctor);
      showToast(res.message, "info");
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  // Subscribe flow
  if (!("Notification" in window)) {
    showToast("هذا المتصفح لا يدعم إشعارات النظام — ستصلك كل الإشعارات داخل صندوق الإشعارات هنا.", "warning");
    return;
  }

  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    showToast("تم رفض إذن الإشعارات. يمكنك تفعيلها من إعدادات المتصفح للموقع.", "warning");
    return;
  }

  const vapidKey = currentDoctorData.vapid_public_key || "";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !vapidKey) {
    showToast("تم تفعيل تنبيهات المتصفح! (لإشعارات الخلفية عند إغلاق التطبيق، افتح الموقع عبر HTTPS).", "info");
    return;
  }

  try {
    const reg = swRegistration || (await navigator.serviceWorker.ready);
    const appServerKey = urlBase64ToUint8Array(vapidKey);
    let sub = await reg.pushManager.getSubscription();
    // Always re-subscribe cleanly if key changed or stale subscription exists
    if (sub) {
      try {
        await sub.unsubscribe();
      } catch (_) {}
      sub = null;
    }
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: appServerKey,
    });
    const res = await apiFetch("/api/doctor/push/subscribe", {
      method: "POST",
      body: JSON.stringify({ subscription: sub.toJSON() }),
    });
    renderDoctorPortal(res.doctor);
    showToast(res.message, "success");
  } catch (err) {
    showToast(`تعذر تفعيل إشعارات الخلفية: ${err.message || "يرجى التأكد من فتح التطبيق من الشاشة الرئيسية (HTTPS)."}`, "warning");
  }
}

function renderDoctorNotifications(notifs, unreadCount) {
  const listEl = document.getElementById("dpNotificationsList");
  const badgeEl = document.getElementById("dpUnreadBadge");
  const markAllBtn = document.getElementById("dpMarkAllReadBtn");
  if (!listEl) return;

  if (notifs.length > 0 && notifs[0].id > lastSeenDoctorNotifId) {
    lastSeenDoctorNotifId = notifs[0].id;
  }

  if (badgeEl) {
    badgeEl.textContent = `${unreadCount} جديد`;
    badgeEl.classList.toggle("hidden", unreadCount <= 0);
  }
  if (markAllBtn) {
    markAllBtn.classList.toggle("hidden", unreadCount <= 0);
  }

  if (!notifs.length) {
    listEl.innerHTML = `<p class="muted small" style="text-align:center;padding:14px;">لا توجد إشعارات من اللجنة الامتحانية بعد.</p>`;
    return;
  }

  listEl.innerHTML = notifs
    .map(
      (n) => `
      <div class="dp-notif-item ${n.is_read ? "is-read" : "is-unread"}" onclick="markSingleDoctorNotificationRead(${n.id}, ${n.is_read ? "true" : "false"})">
        <div class="dp-notif-head">
          <strong>${escapeHtml(n.title)}</strong>
          <div style="display:flex;align-items:center;gap:6px;">
            ${!n.is_read ? `<span class="badge badge-red">جديد</span>` : ""}
            <span class="muted small" style="font-variant-numeric:tabular-nums;">${escapeHtml(n.created_at)}</span>
          </div>
        </div>
        <div class="dp-notif-body">${escapeHtml(n.body)}</div>
      </div>`
    )
    .join("");
}

async function markSingleDoctorNotificationRead(notifId, alreadyRead) {
  if (alreadyRead) return;
  try {
    const res = await apiFetch("/api/doctor/notifications/read", {
      method: "POST",
      body: JSON.stringify({ notification_id: notifId }),
    });
    renderDoctorNotifications(res.notifications, res.unread_count);
  } catch (_) {}
}

async function markAllDoctorNotificationsRead() {
  try {
    const res = await apiFetch("/api/doctor/notifications/read", {
      method: "POST",
      body: JSON.stringify({ mark_all: true }),
    });
    renderDoctorNotifications(res.notifications, res.unread_count);
    showToast("تم تحديد جميع الإشعارات كمقروءة.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function refreshDoctorNotifications(manual = false) {
  if (currentAuthRole !== "doctor") return;
  try {
    const res = await apiFetch("/api/doctor/notifications");
    const notifs = res.notifications || [];
    const newest = notifs[0];
    if (!manual && newest && newest.id > lastSeenDoctorNotifId && !newest.is_read) {
      showToast(`🔔 ${newest.title}`, "info");
      if ("Notification" in window && Notification.permission === "granted") {
        try {
          if (swRegistration) {
            swRegistration.showNotification(newest.title, {
              body: newest.body,
              icon: "/static/images/icon-192.png",
              dir: "rtl",
              lang: "ar",
            });
          } else {
            new Notification(newest.title, { body: newest.body, icon: "/static/images/icon-192.png" });
          }
        } catch (_) {}
      }
    }
    renderDoctorNotifications(notifs, res.unread_count || 0);
    if (manual) showToast("تم تحديث الإشعارات.", "info");
  } catch (_) {}
}

function startDoctorNotificationPolling() {
  stopDoctorNotificationPolling();
  doctorNotifPollTimer = setInterval(() => {
    if (currentAuthRole === "doctor" && !document.hidden) {
      refreshDoctorNotifications(false);
    }
  }, 30000);
}

function stopDoctorNotificationPolling() {
  if (doctorNotifPollTimer) {
    clearInterval(doctorNotifPollTimer);
    doctorNotifPollTimer = null;
  }
}

/* ==================== INTERACTIVE SPOTLIGHT GUIDED TOUR ==================== */
const TOUR_STORAGE_KEYS = {
  admin: "uob_tour_done_admin_v1",
  doctor: "uob_tour_done_doctor_v1",
};

const ADMIN_TOUR_STEPS = [
  {
    icon: "👋",
    title: "مرحباً بك في لوحة إدارة اللجنة الامتحانية!",
    selector: null,
    tab: "matrix",
    body: `
      <p>هذه <strong>جولة تعريفية سريعة لأول مرة</strong> تشرح لك كل جزء وزر في واجهة الأدمن حتى تتحكم بالنظام بكل سهولة واحترافية.</p>
      <ul>
        <li>النظام يمنع تكرار نفس المراقب في قاعتين بنفس اليوم تلقائياً.</li>
        <li>يحسب الحصص حسب اللقب العلمي ويخصم حصص اللجان تلقائياً.</li>
        <li>يمكنك إعادة هذا الشرح في أي وقت من زر <strong>«❓ شرح النظام»</strong> في الشريط العلوي.</li>
      </ul>`,
  },
  {
    icon: "🧭",
    title: "القائمة الجانبية (التنقل بين أقسام النظام)",
    selector: ".sidebar-nav",
    tab: "matrix",
    body: `
      <p>من هنا تتنقل بين الأقسام الستة الرئيسية للنظام:</p>
      <ul>
        <li><strong>🏠 الرئيسية (المصفوفة الشاملة):</strong> جدول توزيع المراقبين على الأيام والقاعات.</li>
        <li><strong>📅 إعداد أيام الامتحانات:</strong> تحديد تواريخ الامتحانات وأوقاتها واستبعاد العطل.</li>
        <li><strong>🛡️ اللجنة الامتحانية والحصص:</strong> أرصدة الألقاب العلمية وأعضاء اللجان والخصومات.</li>
        <li><strong>👥 التدريسيون والأكواد:</strong> إدارة التدريسيين وتوليد أكواد دخول الموبايل.</li>
        <li><strong>🕒 سجل التعديلات & ⚙️ الإعدادات:</strong> توثيق العمليات والتحكم الكامل بالنظام.</li>
      </ul>`,
  },
  {
    icon: "📆",
    title: "الشريط العلوي والفصل الدراسي",
    selector: ".top-header",
    tab: "matrix",
    body: `
      <p>يظهر هنا عنوان الدورة واسم الكلية، بالإضافة إلى:</p>
      <ul>
        <li><strong>محدد الفصل الدراسي:</strong> لتبديل عنوان الفصل (الأول / الثاني / الدور الثاني) ويظهر تلقائياً في الطباعة وملفات Excel.</li>
        <li><strong>❓ شرح النظام:</strong> لإعادة فتح هذه الجولة التعريفية متى شئت.</li>
        <li><strong>🔔 جرس الإشعارات:</strong> ينقلك مباشرة لسجل التعديلات والعمليات.</li>
      </ul>`,
  },
  {
    icon: "📈",
    title: "بطاقات الإحصائيات الفورية (KPIs)",
    selector: ".kpi-grid",
    tab: "matrix",
    body: `
      <p>تعطيك نظرة فورية ومباشرة على حالة التوزيع:</p>
      <ul>
        <li><strong>نسبة اكتمال التوزيع:</strong> مؤشر دائري يوضح نسبة امتلاء القاعات.</li>
        <li><strong>إجمالي الموزعين & المقاعد الشاغرة:</strong> لمعرفة هل بقي أي شاغر يحتاج توزيع.</li>
        <li><strong>الأيام الامتحانية، القاعات، والتدريسيون:</strong> الأعداد الفعّالة حالياً في الجدول.</li>
      </ul>`,
  },
  {
    icon: "⚡",
    title: "شريط الأدوات السريع",
    selector: ".action-toolbar",
    tab: "matrix",
    body: `
      <p>أهم الإجراءات اليومية بضغطة زر واحدة:</p>
      <ul>
        <li><strong>⚡ تشغيل التوزيع التلقائي:</strong> يوزّع المدراء والمراقبين بعدالة على جميع المقاعد الشاغرة دون تعارض.</li>
        <li><strong>+ إضافة قاعة / 📅 إضافة يوم امتحاني:</strong> إضافة سريعة مباشرة من المصفوفة.</li>
        <li><strong>🔔 إرسال إشعارات للمراقبين:</strong> إرسال جدول كل مراقب كإشعار فوري لموبايله، أو تذكير ليوم محدد، أو عبر واتساب وفايبر.</li>
        <li><strong>📊 تصدير Excel & 🖨️ طباعة / PDF:</strong> إصدار جداول وكشوفات رسمية جاهزة.</li>
      </ul>`,
  },
  {
    icon: "✏️",
    title: "وضع المسودة والتراجع الآمن (Draft & Undo)",
    selector: "#draftBanner",
    tab: "matrix",
    body: `
      <p>أي تعديل تجريه على المصفوفة يفتح <strong>وضع المسودة</strong> تلقائياً حتى تعدّل براحتك بدون خوف:</p>
      <ul>
        <li><strong>✓ حفظ واعتماد التوزيع:</strong> يثبّت النسخة النهائية المعتمدة.</li>
        <li><strong>↩️ تراجع خطوة (Undo):</strong> يرجّع آخر حركة (حتى 30 خطوة للخلف!).</li>
        <li><strong>✕ إلغاء المسودة:</strong> يرجعك لآخر نسخة معتمدة قبل التعديلات.</li>
        <li><strong>🔄 الرجوع للتوزيع الأصلي:</strong> يعيدك لنسخة التوزيع التلقائي الأولى.</li>
      </ul>`,
  },
  {
    icon: "🔍",
    title: "الفلاتر والبحث السريع في المصفوفة",
    selector: ".matrix-filters",
    tab: "matrix",
    body: `
      <p>عندما يكون الجدول كبيراً، استخدم الفلاتر للوصول الفوري:</p>
      <ul>
        <li>تصفية حسب <strong>يوم محدد</strong> أو <strong>قسم علمي</strong> (البرمجيات، الشبكات...).</li>
        <li>إظهار <strong>القاعات الشاغرة فقط</strong> أو <strong>المكتملة فقط</strong>.</li>
        <li><strong>البحث السريع:</strong> اكتب اسم أي تدريسي أو كوده <code>001</code> ليتم تظليل كل قاعاته فوراً في المصفوفة!</li>
      </ul>`,
  },
  {
    icon: "⊞",
    title: "المصفوفة الشاملة (قلب النظام التفاعلي)",
    selector: "#matrixTable",
    tab: "matrix",
    body: `
      <p>كل مربع يمثل <strong>(يوم × قاعة)</strong> وفيه مدير القاعة والمراقبون:</p>
      <ul>
        <li><strong>أزرار + و − أعلى كل قاعة:</strong> لتغيير عدد المراقبين المطلوبين في تلك القاعة فوراً.</li>
        <li><strong>اضغط على اسم أي مراقب (أو ⇄):</strong> لاستبداله بمراقب متاح أو <strong>تبادل القاعتين</strong> مع مراقب مكلّف بقاعة أخرى بنفس اليوم!</li>
        <li><strong>+ إضافة مراقب:</strong> يعرض لك المتاحين فقط (ويخفي تلقائياً المكلّفين بنفس اليوم أو المجازين).</li>
        <li><strong>زر ☐ داخل المربع:</strong> لتعطيل القاعة في ذلك اليوم (<strong>قاعة غير مستخدمة</strong>).</li>
        <li><strong>عمود العمليات ⚙️:</strong> توزيع شواغر هذا اليوم فقط (⇄)، تعديل المادة والوقت (✏️)، أو تفريغ اليوم (🗑️).</li>
      </ul>`,
  },
  {
    icon: "🎓",
    title: "ملخص الحصص حسب اللقب العلمي",
    selector: ".matrix-card-footer",
    tab: "matrix",
    body: `
      <p>أسفل المصفوفة يظهر ملخص فوري لعدالة التوزيع حسب كل لقب علمي (أ.د.، أ.م.د.، د.، م.م.) مع مجموع الشواغر والموزّعين وإجمالي المقاعد.</p>`,
  },
  {
    icon: "📅",
    title: "قسم إعداد أيام الامتحانات",
    selector: "#tab-setup",
    tab: "setup",
    body: `
      <p>من هذا القسم تجهّز جدول الدورة الامتحانية بسهولة:</p>
      <ul>
        <li>اختر تاريخ البداية والنهاية والوقت الافتراضي للجلسة.</li>
        <li>استخدم الأزرار السريعة (<strong>الأحد - الخميس</strong> أو <strong>يوم بعد يوم</strong>) أو اضغط على أي يوم لتضمينه/استبعاده.</li>
        <li>اكتب اسم المادة الامتحانية داخل بطاقة كل يوم ثم اضغط <strong>حفظ والانتقال للمصفوفة</strong>.</li>
      </ul>`,
  },
  {
    icon: "🛡️",
    title: "قسم اللجنة الامتحانية والحصص والألقاب",
    selector: "#tab-committees",
    tab: "committees",
    body: `
      <p>تحكم كامل بسياسة الحصص والتخفيضات:</p>
      <ul>
        <li>حدّد <strong>مقدار الخصم</strong> لأعضاء اللجنة الامتحانية واللجنة العلمية (ينخصم تلقائياً من رصيد كل عضو).</li>
        <li>أضف أو أزل أعضاء اللجان بضغطة زر.</li>
        <li>عدّل <strong>الألقاب العلمية</strong>، الحصة الافتراضية لكل لقب، وأولوية استلام إدارة القاعة.</li>
      </ul>`,
  },
  {
    icon: "👥",
    title: "قسم التدريسيين وأكواد دخول الموبايل",
    selector: "#tab-proctors",
    tab: "proctors",
    body: `
      <p>إدارة كاملة للكادر التدريسي وبوابة المراقب:</p>
      <ul>
        <li><strong>📥 استيراد من Excel:</strong> ارفع ملف إكسل لإضافة عشرات التدريسيين دفعة واحدة.</li>
        <li><strong>🔑 توليد أكواد دخول للجميع:</strong> ينشئ كوداً سرياً لكل تدريسي (مثل <code>UOB-XXXX-XXXX</code>) ليدخل به من موبايله ويثبّت التطبيق.</li>
        <li>تقدر تحدد <strong>أيام عدم التفرغ / الإجازات</strong> أو <strong>رصيد مخصص</strong> لأي تدريسي من زر <strong>تعديل</strong>.</li>
      </ul>`,
  },
  {
    icon: "🕒",
    title: "سجل التعديلات والعمليات (Audit Log)",
    selector: "#tab-audit",
    tab: "audit",
    body: `
      <p>يوثّق كل عملية تتم بالنظام بالتاريخ والوقت واسم الأدمن المنفّذ (توزيع تلقائي، تبديل، إرسال إشعارات، إضافة تدريسي...) لضمان الشفافية والمراجعة.</p>`,
  },
  {
    icon: "⚙️",
    title: "الإعدادات الشاملة والنسخ الاحتياطي",
    selector: "#tab-settings",
    tab: "settings",
    body: `
      <p>لوحة التحكم الكاملة بخصائص النظام:</p>
      <ul>
        <li><strong>🎛️ تشغيل/إطفاء الميزات:</strong> يمكنك تفعيل أو إخفاء أي ميزة في النظام فوراً.</li>
        <li><strong>🏛️ هوية الجامعة والكلية:</strong> تعديل الأسماء الظاهرة في الواجهة والطباعة.</li>
        <li><strong>👥 حسابات الأدمن:</strong> إضافة مساعد أدمن أو تغيير كلمات المرور.</li>
        <li><strong>💾 النسخ الاحتياطي والاستعادة:</strong> تحميل نسخة كاملة (<code>.db</code>) واستعادتها بأي وقت.</li>
      </ul>
      <div class="tour-tip">🎉 هسه صرت جاهز 100%! اضغط «إنهاء الشرح» للعودة مباشرة إلى المصفوفة الشاملة.</div>`,
  },
];

const DOCTOR_TOUR_STEPS = [
  {
    icon: "👋",
    title: "أهلاً بك في بوابة التدريسي للمراقبات!",
    selector: null,
    body: `
      <p>شرح سريع لأول مرة يوضّح لك كيف تتابع مراقباتك وتستلم الإشعارات على موبايلك بكل سهولة:</p>
      <ul>
        <li>دخولك محفوظ تلقائياً على هذا الجهاز بدون الحاجة لإدخال الكود كل مرة.</li>
        <li>يمكنك إعادة هذا الشرح في أي وقت من زر <strong>«❓ شرح»</strong> بالأعلى.</li>
      </ul>`,
  },
  {
    icon: "⋮",
    title: "قائمة الخيارات (التثبيت والإشعارات والطباعة)",
    selector: "#dpMenuTriggerBtn",
    fallbackSelector: ".doc-portal-header",
    body: `
      <p>اضغط على زر <strong>الثلاث نقاط (⋮)</strong> بالأعلى للوصول لجميع الأوامر:</p>
      <ul>
        <li><strong>📲 تثبيت على الشاشة الرئيسية:</strong> لإضافة التطبيق كأيقونة على موبايلك.</li>
        <li><strong>🔔 تفعيل إشعارات الموبايل:</strong> لاستلام التنبيهات الفورية.</li>
        <li><strong>🖨️ طباعة جدولي & ❓ شرح البوابة & ↪ تسجيل الخروج.</strong></li>
      </ul>`,
  },
  {
    icon: "📊",
    title: "بطاقة بياناتك وحصتك من المراقبات",
    selector: ".doc-welcome-card",
    body: `
      <p>تعرض لك إجمالي المراقبات المقررة لك، حصتك الكلية، المتبقي من رصيدك، وعدد المرات المكلّف فيها كـ <strong>مدير قاعة</strong>.</p>`,
  },
  {
    icon: "📱",
    title: "اختيار تطبيق استلام الرسائل (واتساب / فايبر)",
    selector: "#dpChannelCard",
    body: `
      <p>بضغطة زر واحدة حدّد أين تحب تستلم رسائل وتذكيرات المراقبة (<strong>واتساب</strong> أو <strong>فايبر</strong> أو كلاهما)، وسيتحدّث اختيارك تلقائياً في لوحة اللجنة الامتحانية!</p>`,
  },
  {
    icon: "📅",
    title: "جدول القاعات المكلّف بها",
    selector: "#dpScheduleContainer",
    body: `
      <p>يعرض لك جدول مراقباتك بالتفصيل: اليوم، التاريخ، الوقت، المادة، اسم القاعة وموقعها، دورك (مدير قاعة أو مراقب)، وأسماء الزملاء معك في نفس القاعة.</p>`,
  },
];

let activeTourState = {
  role: null,
  steps: [],
  index: 0,
  active: false,
};

function maybeStartFirstTimeTour(role) {
  if (!isFeatOn("feat_guided_tour")) return;
  const key = TOUR_STORAGE_KEYS[role];
  if (!key || localStorage.getItem(key) === "1") return;
  if (activeTourState.active) return;

  const splash = document.getElementById("athenaSplash");
  const splashVisible = splash && !splash.classList.contains("hidden");
  const delay = splashVisible ? 2200 : 400;

  setTimeout(() => {
    if (currentAuthRole !== role) return;
    if (localStorage.getItem(key) === "1") return;
    startGuidedTour(role, false);
  }, delay);
}

function startGuidedTour(role, forceManual = false) {
  const rawSteps = role === "admin" ? ADMIN_TOUR_STEPS : DOCTOR_TOUR_STEPS;
  // Filter out steps whose feature container is hidden via feature flags
  const steps = rawSteps.filter((st) => {
    if (!st.selector) return true;
    const el = document.querySelector(st.selector) || (st.fallbackSelector && document.querySelector(st.fallbackSelector));
    if (!el) return false;
    if (el.classList.contains("feature-disabled-hidden")) return false;
    return true;
  });
  if (!steps.length) return;

  activeTourState = {
    role,
    steps,
    index: 0,
    active: true,
    forceManual,
  };

  document.getElementById("guidedTourOverlay").classList.remove("hidden");
  renderCurrentTourStep();
}

function getTourTargetElement(step) {
  if (!step || !step.selector) return null;
  let el = document.querySelector(step.selector);
  if (el && (el.offsetParent !== null || el.getBoundingClientRect().width > 0)) {
    return el;
  }
  if (step.fallbackSelector) {
    el = document.querySelector(step.fallbackSelector);
    if (el && (el.offsetParent !== null || el.getBoundingClientRect().width > 0)) {
      return el;
    }
  }
  return null;
}

function renderCurrentTourStep() {
  if (!activeTourState.active) return;
  const { role, steps, index } = activeTourState;
  const step = steps[index];
  if (!step) {
    endGuidedTour(true);
    return;
  }

  // Switch Admin tab automatically if step targets another section
  if (role === "admin" && step.tab) {
    switchTab(step.tab);
  }

  const total = steps.length;
  document.getElementById("tourStepPill").textContent = `خطوة ${index + 1} من ${total}`;
  document.getElementById("tourProgressFill").style.width = `${Math.round(((index + 1) / total) * 100)}%`;
  document.getElementById("tourIcon").textContent = step.icon || "✨";
  document.getElementById("tourTitle").textContent = step.title;
  document.getElementById("tourBody").innerHTML = step.body;

  const prevBtn = document.getElementById("tourPrevBtn");
  const nextBtn = document.getElementById("tourNextBtn");
  prevBtn.disabled = index === 0;
  nextBtn.textContent = index === total - 1 ? "✓ إنهاء الشرح" : "التالي ←";

  const dotsEl = document.getElementById("tourDots");
  dotsEl.innerHTML = steps
    .map(
      (_, i) =>
        `<span class="tour-dot ${i === index ? "active" : ""}" onclick="jumpToTourStep(${i})" title="خطوة ${i + 1}"></span>`
    )
    .join("");

  const target = getTourTargetElement(step);
  if (target) {
    target.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
    setTimeout(() => positionTourSpotlightAndCard(target), 260);
  } else {
    positionTourSpotlightAndCard(null);
  }
}

function positionTourSpotlightAndCard(target) {
  const spot = document.getElementById("tourSpotlight");
  const card = document.getElementById("tourCard");
  if (!spot || !card) return;

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const pad = 8;

  if (!target) {
    spot.classList.add("centered-mode");
    card.style.left = `${Math.max(12, Math.round((vw - card.offsetWidth) / 2))}px`;
    card.style.top = `${Math.max(14, Math.round((vh - card.offsetHeight) / 2))}px`;
    return;
  }

  spot.classList.remove("centered-mode");
  const rect = target.getBoundingClientRect();
  // Clamp highlight box within viewport so giant sections look clean
  const top = Math.max(8, rect.top - pad);
  const left = Math.max(8, rect.left - pad);
  const right = Math.min(vw - 8, rect.right + pad);
  const bottom = Math.min(vh - 8, rect.bottom + pad);
  const width = Math.max(40, right - left);
  const height = Math.max(36, bottom - top);

  spot.style.top = `${top}px`;
  spot.style.left = `${left}px`;
  spot.style.width = `${width}px`;
  spot.style.height = `${height}px`;

  // Position card smartly below, above, beside, or centered cleanly inside viewport
  const cardW = Math.min(440, vw - 24);
  const cardH = card.offsetHeight || 260;
  const gap = 14;

  let cardTop;
  let cardLeft = Math.min(Math.max(12, left + width / 2 - cardW / 2), vw - cardW - 12);

  if (bottom + gap + cardH <= vh - 10) {
    cardTop = bottom + gap;
  } else if (top - gap - cardH >= 10) {
    cardTop = top - gap - cardH;
  } else if (left - gap - cardW >= 10) {
    cardLeft = left - gap - cardW;
    cardTop = Math.min(Math.max(14, top), vh - cardH - 14);
  } else if (right + gap + cardW <= vw - 10) {
    cardLeft = right + gap;
    cardTop = Math.min(Math.max(14, top), vh - cardH - 14);
  } else {
    cardTop = Math.max(14, Math.round((vh - cardH) / 2));
    cardLeft = Math.max(12, Math.round((vw - cardW) / 2));
  }

  card.style.top = `${Math.round(cardTop)}px`;
  card.style.left = `${Math.round(cardLeft)}px`;
}

function nextTourStep() {
  if (!activeTourState.active) return;
  if (activeTourState.index >= activeTourState.steps.length - 1) {
    endGuidedTour(true);
  } else {
    activeTourState.index += 1;
    renderCurrentTourStep();
  }
}

function prevTourStep() {
  if (!activeTourState.active || activeTourState.index <= 0) return;
  activeTourState.index -= 1;
  renderCurrentTourStep();
}

function jumpToTourStep(idx) {
  if (!activeTourState.active) return;
  if (idx >= 0 && idx < activeTourState.steps.length) {
    activeTourState.index = idx;
    renderCurrentTourStep();
  }
}

function endGuidedTour(markCompleted = true) {
  const role = activeTourState.role;
  if (markCompleted && role && TOUR_STORAGE_KEYS[role]) {
    localStorage.setItem(TOUR_STORAGE_KEYS[role], "1");
  }
  activeTourState.active = false;
  document.getElementById("guidedTourOverlay").classList.add("hidden");
  if (role === "admin") {
    switchTab("matrix");
  }
}

window.addEventListener("resize", () => {
  if (activeTourState.active) {
    const step = activeTourState.steps[activeTourState.index];
    positionTourSpotlightAndCard(getTourTargetElement(step));
  }
});

document.addEventListener("keydown", (e) => {
  if (!activeTourState.active) return;
  if (e.key === "Escape") {
    endGuidedTour(true);
  } else if (e.key === "ArrowLeft" || e.key === "Enter") {
    e.preventDefault();
    nextTourStep();
  } else if (e.key === "ArrowRight") {
    e.preventDefault();
    prevTourStep();
  }
});
