(() => {
  const BLOCKED_BUTTON_RE = /\b(cancel|back|close|sign\s*in|log\s*in|discard|delete|remove|previous|dismiss)\b/i;

  function queryAllDeep(root, selector, out = [], _visited = new Set()) {
    if (!root || _visited.has(root)) return out;
    _visited.add(root);
    try {
      const matched = root.querySelectorAll(selector);
      for (const node of matched) out.push(node);
    } catch (_) {}

    let allNodes = [];
    try {
      allNodes = root.querySelectorAll("*");
    } catch (_) {}
    for (const el of allNodes) {
      if (el.shadowRoot) {
        queryAllDeep(el.shadowRoot, selector, out, _visited);
      }
      if (el.tagName === "IFRAME") {
        try {
          if (el.contentDocument) {
            queryAllDeep(el.contentDocument, selector, out, _visited);
          }
        } catch (_) {}
      }
    }
    return out;
  }

  function isElementVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const win = el.ownerDocument?.defaultView || window;
    const st = win.getComputedStyle ? win.getComputedStyle(el) : null;
    if (st && (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") === 0)) {
      return false;
    }
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    let cur = el.parentElement;
    let hops = 0;
    while (cur && hops < 12) {
      const pst = win.getComputedStyle ? win.getComputedStyle(cur) : null;
      if (pst && (pst.display === "none" || pst.visibility === "hidden" || parseFloat(pst.opacity || "1") === 0)) {
        return false;
      }
      cur = cur.parentElement;
      hops++;
    }
    return true;
  }

  function findCustomHostElement(el) {
    let cur = el;
    let root = el.getRootNode ? el.getRootNode() : null;
    if (root && root.host && root.host.tagName && root.host.tagName.includes("-")) {
      return root.host;
    }
    let hops = 0;
    while (cur && hops < 4) {
      if (cur !== el && cur.tagName && cur.tagName.includes("-")) {
        return cur;
      }
      cur = cur.parentElement;
      hops++;
    }
    return null;
  }

  const sjaHostByUid = new Map();

  function isNoiseText(txt) {
    if (!txt) return true;
    const t = txt.trim();
    if (!t || t.length > 320) return true;
    if (/^\d+\s*characters?\s*left$/i.test(t)) return true;
    if (/^write your answer here$/i.test(t)) return true;
    if (/^all questions marked with/i.test(t)) return true;
    return false;
  }

  function findForLabel(el) {
    if (!el || !el.id) return null;
    const targetId = String(el.id);
    const roots = [];
    const rootNode = el.getRootNode ? el.getRootNode() : document;
    if (rootNode) roots.push(rootNode);
    if (!roots.includes(document)) roots.push(document);
    for (const r of roots) {
      const labels = queryAllDeep(r, "label");
      for (const lbl of labels) {
        if (lbl.htmlFor === targetId) return lbl;
      }
    }
    return null;
  }

  function getOptionText(el) {
    const forLbl = findForLabel(el);
    if (forLbl && (forLbl.innerText || "").trim()) return forLbl.innerText.trim();
    const wrapLbl = el.closest("label");
    if (wrapLbl && (wrapLbl.innerText || "").trim()) return wrapLbl.innerText.trim();
    const aria = el.getAttribute("aria-label") || "";
    if (aria.trim()) return aria.trim();
    const role = el.getAttribute("role") || "";
    if (role === "radio" || role === "checkbox") {
      const own = (el.innerText || "").trim();
      if (own) return own;
    }
    return (el.parentElement?.innerText || el.value || "").trim();
  }

  function getQuestionTextForControl(el) {
    if (!el) return "";
    const idLow = (el.id || "").toLowerCase();
    if (idLow.includes("country-codes") || (el.closest && el.closest(".phone-row__prefix"))) {
      return "Country code";
    }
    const role = (el.getAttribute("role") || "").toLowerCase();
    const isChoice = el.type === "radio" || el.type === "checkbox" || role === "radio";

    if (isChoice) {
      const qContainer = el.closest(
        ".single-answer-question-container, .question-container, [role='radiogroup'], fieldset, .q-block, .form-group"
      );
      if (qContainer) {
        const qHead = qContainer.querySelector(".question-text, legend, .question-title, p, h3, h4");
        if (qHead && !isNoiseText(qHead.innerText)) {
          return qHead.innerText.trim();
        }
      }
      const listContainer = el.closest("ul, .answer-options, [role='radiogroup'], fieldset") || el.parentElement?.parentElement;
      if (listContainer) {
        let prev = listContainer.previousElementSibling;
        while (prev) {
          const txt = (prev.innerText || "").trim();
          if (!isNoiseText(txt)) return txt;
          prev = prev.previousElementSibling;
        }
      }
    }

    const explicitLbl = findForLabel(el);
    if (explicitLbl && !isNoiseText(explicitLbl.innerText)) return explicitLbl.innerText.trim();
    const parentLabel = el.closest("label");
    if (parentLabel && !isNoiseText(parentLabel.innerText)) return parentLabel.innerText.trim();
    const ariaLabel = el.getAttribute("aria-label") || "";
    if (!isNoiseText(ariaLabel)) return ariaLabel.trim();

    let node = el;
    for (let depth = 0; depth < 5 && node; depth++) {
      let prev = node.previousElementSibling;
      while (prev) {
        const txt = (prev.innerText || "").trim();
        if (!isNoiseText(txt)) return txt;
        prev = prev.previousElementSibling;
      }
      const lbl = node.querySelector(".question-text, label, legend, [data-automation-id='formLabel'], p, h3, h4");
      if (lbl && !isNoiseText(lbl.innerText)) return lbl.innerText.trim();
      node = node.parentElement;
    }

    return el.getAttribute("placeholder") || el.name || "";
  }

  function extractConstraints(el) {
    const tag = el.tagName.toLowerCase();
    const type = (el.type || "").toLowerCase();
    const minAttr = el.getAttribute("min");
    const maxAttr = el.getAttribute("max");
    const minLenAttr = el.getAttribute("minlength");
    const maxLenAttr = el.getAttribute("maxlength");
    const stepAttr = el.getAttribute("step");

    let maxChars = maxLenAttr && !Number.isNaN(Number(maxLenAttr)) ? Number(maxLenAttr) : null;
    if (maxChars === null) {
      const siblingText = (el.parentElement?.innerText || "");
      const m = siblingText.match(/(\d+)\s*characters?\s*left/i) || siblingText.match(/max(?:imum)?\s*(\d+)\s*chars?/i);
      if (m) maxChars = Number(m[1]);
    }

    const integerOnly =
      (type === "number" || el.getAttribute("inputmode") === "numeric") &&
      (!stepAttr || stepAttr === "1" || /^\d+$/.test(stepAttr));

    return {
      min: minAttr !== null && minAttr !== "" && !Number.isNaN(Number(minAttr)) ? Number(minAttr) : null,
      max: maxAttr !== null && maxAttr !== "" && !Number.isNaN(Number(maxAttr)) ? Number(maxAttr) : null,
      min_length: minLenAttr !== null && minLenAttr !== "" && !Number.isNaN(Number(minLenAttr)) ? Number(minLenAttr) : null,
      max_chars: maxChars,
      integer_only: Boolean(integerOnly),
      tag,
    };
  }

  function detectPlatform(url = window.location.href, title = document.title, bodySample = "") {
    const u = (url || "").toLowerCase();
    const t = (title || "").toLowerCase();
    const d = (bodySample || document.body?.innerHTML?.slice(0, 6000) || "").toLowerCase();
    if (u.includes("myworkdayjobs.com") || (d.includes("data-automation-id=") && d.includes("legalnamesection"))) return "workday";
    if (u.includes("naukri.com") || d.includes("chatbot_drawer") || d.includes("srp-jobtuple-wrapper")) return "naukri";
    if (u.includes("linkedin.com") || d.includes("jobs-easy-apply-modal") || d.includes("artdeco-modal")) return "linkedin";
    if (u.includes("indeed.com") || d.includes("indeedapply")) return "indeed";
    if (u.includes("hirist.com") || u.includes("hirist.tech") || (d.includes("single-answer-question-container") && d.includes("characters left"))) return "hirist";
    if (u.includes("instahyre.com") || u.includes("instahire") || t.includes("instahyre")) return "instahire";
    if (u.includes("hireease")) return "hireease";
    if (u.includes("greenhouse.io")) return "greenhouse";
    if (u.includes("jobs.lever.co")) return "lever";
    return "generic";
  }

  function scoreActionButtons(root = document) {
    const candidates = queryAllDeep(root, "button, input[type='submit'], input[type='button'], [role='button'], a.btn, a[role='button']");
    const buckets = { apply: [], next: [], continue: [], submit: [], blocked: [] };

    candidates.forEach((btn, idx) => {
      if (!isElementVisible(btn)) return;
      const text = (btn.innerText || btn.value || btn.getAttribute("aria-label") || "").trim();
      if (!text) return;

      const btnId = btn.getAttribute("data-autopilot-btn-id") || `autopilot-btn-${idx}`;
      btn.setAttribute("data-autopilot-btn-id", btnId);

      const clsLow = (typeof btn.className === "string" ? btn.className : "").toLowerCase();
      const entry = {
        id: btnId,
        text,
        disabled: Boolean(btn.disabled || btn.getAttribute("aria-disabled") === "true" || clsLow.includes("--disabled") || /\bdisabled\b/.test(clsLow)),
        score: 0,
        intent: "other",
      };

      if (BLOCKED_BUTTON_RE.test(text)) {
        entry.score = -100;
        entry.intent = "blocked";
        buckets.blocked.push(entry);
        return;
      }

      const low = text.toLowerCase();
      if (/submit\s*application|final\s*submit|\bsubmit\b/.test(low)) {
        entry.score = low.includes("submit application") ? 100 : 90;
        entry.intent = "final";
        buckets.submit.push(entry);
      } else if (/save\s*and\s*continue|\bcontinue\b|\breview\b/.test(low)) {
        entry.score = 80;
        entry.intent = "step";
        buckets.continue.push(entry);
      } else if (/\bnext\b|\bproceed\b/.test(low)) {
        entry.score = 75;
        entry.intent = "step";
        buckets.next.push(entry);
      } else if (/easy\s*apply|apply\s*now|\bapply\b/.test(low)) {
        entry.score = low.includes("easy apply") ? 95 : 85;
        entry.intent = "apply";
        buckets.apply.push(entry);
      }
    });

    for (const key of Object.keys(buckets)) {
      buckets[key].sort((a, b) => b.score - a.score);
    }
    return buckets;
  }

  function scanPageErrors(root = document) {
    const errors = [];
    const seenMsgs = new Set();

    const invalidControls = queryAllDeep(root, "[data-sja-uid]").filter((el) => {
      if (!isElementVisible(el)) return false;
      const ariaInv = (el.getAttribute("aria-invalid") || "").toLowerCase() === "true";
      const rowInvalid = Boolean(el.closest(".input-row--invalid, .oj-invalid, .has-error, .field-error"));
      return ariaInv || rowInvalid;
    });

    for (const el of invalidControls) {
      const uid = el.getAttribute("data-sja-uid") || "";
      const row = el.closest(".input-row, .form-group, .field-wrapper, .oj-form-control") || el.parentElement;
      const lbl = getQuestionTextForControl(el) || uid;
      let errMsg = "";
      if (row) {
        const msgNodes = row.querySelectorAll("[role='alert'], .input-row__validation, .oj-message-summary, .error, .err-msg, .validation-message, p, span");
        for (const m of msgNodes) {
          if (!isElementVisible(m)) continue;
          const t = (m.innerText || "").replace(/\s+/g, " ").trim();
          if (t && /\b(required|invalid|enter a valid|must be|cannot be blank)\b/i.test(t) && !/^fields marked with/i.test(t)) {
            errMsg = t;
            break;
          }
        }
      }
      if (!errMsg) errMsg = `${lbl || uid} is invalid or required`;
      seenMsgs.add(errMsg);
      errors.push({ uid, label: lbl, message: errMsg });
    }

    const msgCandidates = queryAllDeep(
      root,
      "[role='alert'], .input-row__validation, .oj-message-summary, .oj-message-detail, .error, .err-msg, .error-msg, .validation-message, p, span, div"
    );
    for (const n of msgCandidates) {
      if (!isElementVisible(n) || n.children.length > 1) continue;
      const t = (n.innerText || "").replace(/\s+/g, " ").trim();
      if (!t || t.length < 4 || t.length > 220) continue;
      if (/^(fields marked with an asterisk|all questions marked with|\* required)/i.test(t)) continue;
      const cls = (typeof n.className === "string" ? n.className : "").toLowerCase();
      const st = window.getComputedStyle ? window.getComputedStyle(n) : null;
      const col = st?.color || "";
      const isRed = /^rgba?\(\s*(1[6-9]\d|2\d\d)\s*,\s*\d{1,2}\s*,\s*\d{1,2}/.test(col);
      const isErrNode =
        n.getAttribute("role") === "alert" ||
        /\b(validation|error|err-msg|invalid|message-summary)\b/.test(cls) ||
        isRed;
      if (!isErrNode) continue;
      if (!/\b(required|is required|invalid|enter a valid|must be|cannot be blank|missing)\b/i.test(t)) continue;
      if (seenMsgs.has(t)) continue;
      seenMsgs.add(t);
      const row = n.closest(".input-row, .form-group, .oj-form-control, .field-wrapper");
      const nearCtrl = row ? row.querySelector("[data-sja-uid]") : null;
      errors.push({
        uid: nearCtrl ? nearCtrl.getAttribute("data-sja-uid") || "" : "",
        label: nearCtrl ? getQuestionTextForControl(nearCtrl) : "",
        message: t,
      });
    }

    return { hasErrors: errors.length > 0, errors };
  }

  function stampFields(root = document) {
    sjaHostByUid.clear();
    queryAllDeep(root, "[data-sja-uid]").forEach((oldEl) => oldEl.removeAttribute("data-sja-uid"));
    const allRaw = queryAllDeep(root, "input, textarea, select, [role='radio'], [contenteditable='true']");
    const visibleControls = [];
    let n = 0;

    for (const el of allRaw) {
      const type = (el.type || "").toLowerCase();
      if (type === "hidden" || type === "submit" || type === "button" || type === "reset") continue;
      const idLow = (el.id || "").toLowerCase();
      const nameLow = (el.name || "").toLowerCase();
      if (idLow.includes("honey-pot") || nameLow.includes("honey-pot") || nameLow === "honeypot") continue;

      let vis = isElementVisible(el);
      if (!vis && (type === "radio" || type === "checkbox")) {
        const lbl = findForLabel(el) || el.closest("label");
        if (lbl && isElementVisible(lbl)) vis = true;
      }
      if (!vis) continue;
      if (el.getAttribute("aria-hidden") === "true" && type !== "radio" && type !== "checkbox") continue;

      const uid = `f${++n}`;
      el.setAttribute("data-sja-uid", uid);
      const host = findCustomHostElement(el);
      if (host) {
        host.setAttribute("data-sja-host-uid", uid);
        sjaHostByUid.set(uid, host);
      }
      visibleControls.push({ el, uid, host });
    }
    return visibleControls;
  }

  function buildPageSnapshot() {
    const titleEl = document.querySelector("h1, [data-automation-id='jobPostingHeader']");
    const jobTitle = titleEl ? titleEl.innerText.trim() : document.title;
    const platform = detectPlatform(window.location.href, document.title);

    const turnApi = window.__AUTOPILOT_CHAT_TURN__;
    if (turnApi && typeof turnApi.findActiveOverlay === "function") {
      const overlay = turnApi.findActiveOverlay(document);
      if (overlay) {
        const turnSnap = turnApi.readCurrentChatTurn(overlay);
        if (turnSnap) {
          const stepSaveBtns = (turnSnap.buttons || []).filter((b) => b.intent === "step_save");
          const blockedBtns = (turnSnap.buttons || []).filter((b) => b.intent === "blocked");
          return {
            ...turnSnap,
            platform,
            url: window.location.href,
            title: document.title,
            job_title: jobTitle,
            company: window.location.hostname.replace("www.", "").split(".")[0],
            jd_text: (document.body?.innerText || "").slice(0, 4500),
            buttons_scored: {
              apply: [],
              next: [],
              continue: stepSaveBtns,
              submit: [],
              blocked: blockedBtns,
            },
            timestamp: Date.now(),
          };
        }
      }
    }

    const stampedControls = stampFields(document);

    const fields = [];
    const choiceGroups = new Map();

    stampedControls.forEach(({ el, uid, host }, idx) => {
      const autoId = `autopilot-field-${idx}`;
      el.setAttribute("data-autopilot-id", autoId);

      const tag = el.tagName.toLowerCase();
      const role = (el.getAttribute("role") || "").toLowerCase();
      const rawType = (el.type || "").toLowerCase();

      if (rawType !== "file" && el.closest(".dropzone, [class*='dropzone'], [data-dropzone]")) {
        return;
      }

      if (rawType === "radio" || role === "radio") {
        const container = el.closest(".single-answer-question-container, .question-container, [role='radiogroup'], fieldset, .answer-options, ul") || el.parentElement?.parentElement;
        const gKey = el.name || container?.id || `radio_${idx}`;
        const qText = getQuestionTextForControl(el);
        const optText = getOptionText(el);
        if (!choiceGroups.has(gKey)) {
          const grp = {
            id: autoId,
            uid,
            question_id: el.name || container?.id || autoId,
            question_text: qText,
            label: qText,
            tag: "radio_group",
            type: "radio_group",
            control_type: "radio_group",
            field_type: "single_choice",
            required: qText.includes("*") || el.required,
            constraints: { min: null, max: null, max_chars: null, integer_only: false },
            options: [],
            current_value: "",
          };
          choiceGroups.set(gKey, grp);
          fields.push(grp);
        }
        const grp = choiceGroups.get(gKey);
        const optIndex = grp.options.length + 1;
        const isChecked = rawType === "radio" ? Boolean(el.checked) : el.getAttribute("aria-checked") === "true";
        if (isChecked) grp.current_value = optText;
        grp.options.push({
          id: autoId,
          option_id: `o${optIndex}`,
          text: optText,
          value: el.value || optText,
          checked: isChecked,
        });
        return;
      }

      if (rawType === "checkbox") {
        const container = el.closest(".single-answer-question-container, .question-container, [role='group'], fieldset, ul, .q-block") || el.parentElement?.parentElement;
        const qText = getQuestionTextForControl(el);
        const optText = getOptionText(el);
        const peerCount = container ? container.querySelectorAll("input[type='checkbox']").length : 1;
        if (peerCount <= 1 && /agree|consent|terms|privacy|acknowledge|certify/i.test(`${qText} ${optText}`)) {
          fields.push({
            id: autoId,
            question_id: el.id || el.name || autoId,
            question_text: qText || optText,
            label: qText || optText,
            tag,
            type: "checkbox",
            field_type: "consent",
            required: qText.includes("*") || el.required,
            constraints: { min: null, max: null, max_chars: null, integer_only: false },
            options: [{ id: autoId, option_id: "o1", text: optText || "Yes", checked: Boolean(el.checked) }],
            current_value: el.checked ? (optText || "Yes") : "",
          });
          return;
        }
        const gKey = `cb_${container?.id || qText || idx}`;
        if (!choiceGroups.has(gKey)) {
          const grp = {
            id: autoId,
            uid,
            question_id: container?.id || autoId,
            question_text: qText,
            label: qText,
            tag: "checkbox_group",
            type: "checkbox_group",
            control_type: "checkbox_group",
            field_type: "multi_choice",
            required: qText.includes("*") || el.required,
            constraints: { min: null, max: null, max_chars: null, integer_only: false },
            options: [],
            current_value: "",
          };
          choiceGroups.set(gKey, grp);
          fields.push(grp);
        }
        const grp = choiceGroups.get(gKey);
        const optIndex = grp.options.length + 1;
        if (el.checked) grp.current_value = grp.current_value ? `${grp.current_value}, ${optText}` : optText;
        grp.options.push({
          id: autoId,
          option_id: `o${optIndex}`,
          text: optText,
          value: el.value || optText,
          checked: Boolean(el.checked),
        });
        return;
      }

      const qText = getQuestionTextForControl(el);
      let normalizedType = "short_text";
      let controlType = "short_text";
      let opts = [];
      let committed = true;
      const ariaRole = (el.getAttribute("role") || "").toLowerCase();
      const isCombobox = ariaRole === "combobox" || (el.getAttribute("aria-haspopup") || "").toLowerCase() === "listbox" || el.classList.contains("cx-select-input");

      if (tag === "select") {
        normalizedType = "select";
        controlType = "select";
        opts = Array.from(el.options)
          .filter((o) => (o.text || "").trim() && !/^select/i.test((o.text || "").trim()))
          .map((o, oIdx) => ({
            id: autoId,
            option_id: `o${oIdx + 1}`,
            text: (o.text || "").trim(),
            value: o.value,
            checked: Boolean(o.selected),
          }));
      } else if (isCombobox) {
        normalizedType = "combobox";
        controlType = "combobox";
        const shell = el.closest(".select__control, .select-shell, .phone-row__prefix, .iti, [data-testid*='country']");
        const sv = shell ? shell.querySelector(".select__single-value, [class*='singleValue'], .iti__selected-dial-code") : null;
        const typedVal = (el.value || "").trim();
        const selectedAttr = (el.getAttribute("aria-activedescendant") || "").trim();
        // If text is typed into an autocomplete without a committed single-value chip/option, mark committed=false
        if (typedVal && !sv && !selectedAttr && el.getAttribute("aria-expanded") === "true") {
          committed = false;
        }
      } else if (el.isContentEditable) {
        normalizedType = "long_text";
        controlType = "contenteditable";
      } else if (tag === "textarea") {
        normalizedType = "long_text";
        controlType = "long_text";
      } else if (rawType === "number" || el.getAttribute("inputmode") === "numeric") {
        normalizedType = "number";
        controlType = "number";
      } else if (rawType === "date") {
        normalizedType = "date";
        controlType = "date";
      } else if (rawType === "file") {
        normalizedType = "file";
        controlType = "file";
      } else if (rawType === "password") {
        normalizedType = "password";
        controlType = "password";
      }

      let curValue = "";
      if (tag === "select") {
        const selOpt = el.options[el.selectedIndex];
        const selTxt = (selOpt?.text || "").trim();
        curValue = (!el.value || /^[-–\s]*(select|choose|please select)/i.test(selTxt)) ? "" : selTxt;
      } else if (isCombobox) {
        const shell = el.closest(".select__control, .select-shell, .phone-row__prefix, .iti, [data-testid*='country']");
        const sv = shell ? shell.querySelector(".select__single-value, [class*='singleValue'], .iti__selected-dial-code") : null;
        curValue = (sv ? (sv.innerText || "") : (el.value || el.innerText || "")).trim();
      } else {
        curValue = (el.value || el.innerText || "").trim();
      }

      fields.push({
        id: autoId,
        uid,
        host_tag: host ? host.tagName.toLowerCase() : "",
        question_id: el.id || el.getAttribute("data-automation-id") || el.name || uid || autoId,
        question_text: qText,
        label: qText,
        autocomplete: el.getAttribute("autocomplete") || "",
        readonly: Boolean(el.readOnly),
        disabled: Boolean(el.disabled),
        hidden: rawType === "hidden",
        committed,
        tag,
        type: rawType || (tag === "textarea" ? "textarea" : tag),
        control_type: controlType,
        field_type: normalizedType,
        required: qText.includes("*") || el.required || el.getAttribute("aria-required") === "true",
        constraints: extractConstraints(el),
        options: opts,
        current_value: curValue,
      });
    });

    const scoredBtns = scoreActionButtons(document);
    const errReport = scanPageErrors(document);

    return {
      stage: "page_form",
      scope: "page",
      scope_summary: `Scope: page (${fields.length} field(s))`,
      platform,
      host: window.location.hostname || "",
      url: window.location.href,
      title: document.title,
      job_title: jobTitle,
      company: window.location.hostname.replace("www.", "").split(".")[0],
      jd_text: (document.body?.innerText || "").slice(0, 4500),
      fields,
      buttons: scoredBtns,
      page_errors: errReport.errors,
      has_errors: errReport.hasErrors,
      timestamp: Date.now(),
    };
  }

  // ---------------------------------------------------------------------------
  // Milestone 1: Visual Form Field Detection Overlay (Isolated Shadow DOM)
  // ---------------------------------------------------------------------------
  const sjaFieldStatusMap = new Map();

  function isBadgeEligiblePage() {
    const h = (window.location.hostname || "").toLowerCase();
    const u = (window.location.href || "").toLowerCase();
    if (!/^https?:|^file:|^about:blank/i.test(u)) return false;
    if (h.includes("chatgpt.com") || h.includes("chat.openai.com") || h.includes("gemini.google.com")) return false;
    if (u.includes("127.0.0.1:8765") || u.includes("localhost:8765")) return false;
    return true;
  }

  let sjaAnnotationsVisible = true;
  let sjaPanelCollapsed = false;

  function ensureBadgeOverlayContainer() {
    let host = document.getElementById("sja-badge-overlay-host");
    if (!host) {
      host = document.createElement("div");
      host.id = "sja-badge-overlay-host";
      host.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483640;";
      (document.documentElement || document.body).appendChild(host);
    }
    let shadow = host.shadowRoot;
    if (!shadow) {
      shadow = host.attachShadow({ mode: "open" });
      shadow.innerHTML = `
        <style>
          #sja-badges { position: fixed; inset: 0; pointer-events: none; font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
          .sja-badge {
            position: fixed;
            pointer-events: none;
            font-size: 10px;
            font-weight: 600;
            line-height: 1.25;
            padding: 2px 6px;
            border-radius: 4px;
            border: 1px solid #cbd5e1;
            background: #f1f5f9;
            color: #334155;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.14);
            white-space: nowrap;
            max-width: 340px;
            overflow: hidden;
            text-overflow: ellipsis;
          }
          .sja-badge.st-verified { background: #dcfce7; color: #166534; border-color: #86efac; }
          .sja-badge.st-filled { background: #dbeafe; color: #1e40af; border-color: #93c5fd; }
          .sja-badge.st-analyzing { background: #e0f2fe; color: #0369a1; border-color: #7dd3fc; }
          .sja-badge.st-pending, .sja-badge.st-needs_review { background: #fef3c7; color: #92400e; border-color: #fcd34d; }
          .sja-badge.st-failed { background: #fee2e2; color: #991b1b; border-color: #fca5a5; }
          .sja-badge.st-detected { background: #f1f5f9; color: #334155; border-color: #cbd5e1; }
          #sja-panel {
            position: fixed;
            bottom: 14px;
            right: 14px;
            pointer-events: auto;
            font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
            font-size: 11px;
            background: rgba(15, 23, 42, 0.92);
            color: #f8fafc;
            border: 1px solid #334155;
            border-radius: 8px;
            padding: 6px 10px;
            box-shadow: 0 4px 12px rgba(0,0,0,0.25);
            z-index: 2147483645;
          }
          #sja-panel-hdr { display: flex; align-items: center; gap: 8px; font-weight: 700; }
          #sja-panel-body { margin-top: 4px; display: flex; gap: 8px; font-size: 10px; color: #cbd5e1; }
          .sja-btn {
            background: #1e293b; color: #e2e8f0; border: 1px solid #475569;
            border-radius: 4px; padding: 2px 6px; font-size: 10px; cursor: pointer;
          }
        </style>
        <div id="sja-badges"></div>
        <div id="sja-panel">
          <div id="sja-panel-hdr">
            <span>SA Diagnostics</span>
            <button id="sja-toggle-badges" class="sja-btn" type="button">Hide Labels</button>
            <button id="sja-toggle-panel" class="sja-btn" type="button">–</button>
          </div>
          <div id="sja-panel-body">
            <span id="sja-cnt-det">Det: 0</span>
            <span id="sja-cnt-ver" style="color:#86efac;">Ver: 0</span>
            <span id="sja-cnt-rev" style="color:#fcd34d;">Rev: 0</span>
            <span id="sja-cnt-err" style="color:#fca5a5;">Err: 0</span>
          </div>
        </div>
      `;
      shadow.getElementById("sja-toggle-badges")?.addEventListener("click", () => {
        sjaAnnotationsVisible = !sjaAnnotationsVisible;
        const btn = shadow.getElementById("sja-toggle-badges");
        if (btn) btn.textContent = sjaAnnotationsVisible ? "Hide Labels" : "Show Labels";
        renderFieldBadges();
      });
      shadow.getElementById("sja-toggle-panel")?.addEventListener("click", () => {
        sjaPanelCollapsed = !sjaPanelCollapsed;
        const body = shadow.getElementById("sja-panel-body");
        const btn = shadow.getElementById("sja-toggle-panel");
        if (body) body.style.display = sjaPanelCollapsed ? "none" : "flex";
        if (btn) btn.textContent = sjaPanelCollapsed ? "+" : "–";
      });
    }
    return shadow.getElementById("sja-badges");
  }

  function _formatBadgeControlLabel(f) {
    const ct = (f.control_type || f.field_type || "short_text").toLowerCase();
    const opts = Array.isArray(f.options) ? f.options.map((o) => (typeof o === "string" ? o : (o.text || ""))).filter(Boolean) : [];
    if (ct === "radio_group" || ct === "radio") {
      if (opts.length > 0 && opts.length <= 4) return `Choose one: ${opts.join(" / ")}`;
      return opts.length > 0 ? `Radio · ${opts.length} options` : "Radio";
    }
    if (ct === "select" || ct === "combobox") {
      return opts.length > 0 ? `Dropdown · ${opts.length} options` : "Dropdown";
    }
    if (ct === "long_text" || ct === "textarea" || ct === "contenteditable") return "Long text";
    if (ct === "number") return "Number";
    if (ct === "date") return "Date";
    if (ct === "file") return "File";
    if (ct === "checkbox" || ct === "checkbox_group" || ct === "consent" || ct === "multi_choice") return "Checkbox";
    const rawT = (f.type || "").toLowerCase();
    if (rawT === "email") return "Email";
    if (rawT === "tel") return "Phone";
    if (rawT === "url") return "URL";
    return "Text";
  }

  function _resolveBadgeState(f) {
    const override = sjaFieldStatusMap.get(f.question_id) || sjaFieldStatusMap.get(f.uid) || "";
    const norm = String(override || "").toUpperCase();
    if (norm === "VERIFIED") return { cls: "st-verified", label: "Verified ✓" };
    if (norm === "FILLED") return { cls: "st-filled", label: "Filled" };
    if (norm === "ANALYZING") return { cls: "st-analyzing", label: "Analyzing" };
    if (norm === "NEEDS_REVIEW" || norm === "REVIEW_REQUIRED") return { cls: "st-needs_review", label: "Needs review" };
    if (norm === "FAILED") return { cls: "st-failed", label: "Failed" };

    const hasVal = String(f.current_value || "").trim().length > 0;
    if (hasVal) return { cls: "st-filled", label: "Filled" };
    const ct = (f.control_type || f.field_type || "").toLowerCase();
    if (ct === "radio_group" || ct === "radio") return { cls: "st-pending", label: "Pending" };
    return { cls: "st-detected", label: "Empty" };
  }

  function formatFieldBadgeInfo(f) {
    const parts = ["SA", _formatBadgeControlLabel(f), f.required ? "Required" : "Optional"];
    const c = f.constraints || {};
    if (c.min !== null && c.min !== undefined) parts.push(`min ${c.min}`);
    else if (c.min_length !== null && c.min_length !== undefined) parts.push(`min ${c.min_length}`);
    if (c.max !== null && c.max !== undefined) parts.push(`max ${c.max}`);
    else if (c.max_chars !== null && c.max_chars !== undefined) parts.push(`max ${c.max_chars}`);
    const st = _resolveBadgeState(f);
    parts.push(st.label);
    return { text: parts.join(" · "), cls: st.cls };
  }

  function renderFieldBadges(existingSnap = null) {
    if (!isBadgeEligiblePage()) return 0;
    const container = ensureBadgeOverlayContainer();
    if (!container) return 0;
    const snap = existingSnap || buildPageSnapshot();
    const fields = Array.isArray(snap.fields) ? snap.fields : [];
    container.innerHTML = "";
    let rendered = 0;
    let verCnt = 0;
    let revCnt = 0;
    let errCnt = 0;
    for (const f of fields) {
      const st = (sjaFieldStatusMap.get(f.question_id || f.uid) || "").toUpperCase();
      if (st === "VERIFIED") verCnt++;
      else if (st === "NEEDS_REVIEW" || st === "REVIEW_REQUIRED") revCnt++;
      else if (st === "FAILED") errCnt++;
    }
    const shadow = document.getElementById("sja-badge-overlay-host")?.shadowRoot;
    if (shadow) {
      const setTxt = (id, t) => { const n = shadow.getElementById(id); if (n) n.textContent = t; };
      setTxt("sja-cnt-det", `Det: ${fields.length}`);
      setTxt("sja-cnt-ver", `Ver: ${verCnt}`);
      setTxt("sja-cnt-rev", `Rev: ${revCnt}`);
      setTxt("sja-cnt-err", `Err: ${errCnt}`);
    }
    if (!sjaAnnotationsVisible) return 0;

    for (const f of fields) {
      if (f.hidden) continue;
      let targetEl = null;
      if (f.uid) targetEl = document.querySelector(`[data-sja-uid="${f.uid}"]`);
      if (!targetEl && f.id) targetEl = document.querySelector(`[data-autopilot-id="${f.id}"]`);
      if (!targetEl && f.question_id) targetEl = document.getElementById(f.question_id);
      if (!targetEl) continue;

      const anchor = (f.control_type === "radio_group" || f.control_type === "checkbox_group")
        ? (targetEl.closest("[role='radiogroup'], fieldset, .q-block, .form-group") || targetEl)
        : targetEl;
      const rect = anchor.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      if (rect.bottom < 0 || rect.top > window.innerHeight) continue;

      const info = formatFieldBadgeInfo(f);
      const badge = document.createElement("div");
      badge.className = `sja-badge ${info.cls}`;
      badge.setAttribute("data-sja-badge-for", f.question_id || f.uid || "");
      badge.textContent = info.text;
      const topPx = Math.max(4, rect.top - 20);
      const leftPx = Math.max(4, Math.min(rect.left, window.innerWidth - 220));
      badge.style.top = `${topPx}px`;
      badge.style.left = `${leftPx}px`;
      container.appendChild(badge);
      rendered++;
    }
    return rendered;
  }

  function highlightReviewState(opts = {}) {
    const errReport = scanPageErrors(document);
    const failedUids = new Set(opts.failedUids || []);
    for (const err of errReport.errors) {
      if (err.uid) failedUids.add(err.uid);
    }

    const inputs = queryAllDeep(document, "[data-sja-uid]");
    let highlightedInputs = 0;
    for (const el of inputs) {
      const uid = el.getAttribute("data-sja-uid") || "";
      if (failedUids.has(uid) || (el.getAttribute("aria-invalid") || "").toLowerCase() === "true") {
        el.style.outline = "2px solid #f97316";
        el.setAttribute("data-sja-failed", "true");
        continue;
      }
      el.removeAttribute("data-sja-failed");
      const t = (el.type || "").toLowerCase();
      if (t === "hidden" || t === "submit" || t === "button") continue;
      if (t === "radio" || t === "checkbox") {
        if (el.checked) {
          const holder = el.closest(".radio-container, .radio-container-hirist, label") || el.parentElement;
          if (holder) holder.style.outline = "2px solid #10b981";
          highlightedInputs++;
        }
      } else if ((el.value || "").trim()) {
        el.style.outline = "2px solid #10b981";
        highlightedInputs++;
      }
    }

    // Clear previous button highlights first
    queryAllDeep(document, "[data-autopilot-highlighted]").forEach((b) => {
      b.style.outline = "";
      b.style.boxShadow = "";
      b.removeAttribute("data-autopilot-highlighted");
    });

    const buckets = scoreActionButtons(document);
    if (errReport.hasErrors || failedUids.size > 0) {
      return {
        highlightedInputs,
        submitHighlighted: false,
        stepHighlighted: false,
        highlightedKind: "none",
        submitText: "",
        highlightedButtonText: "",
        blockedByErrors: true,
        reason: "Blocked highlighting because page has validation errors or failed required fields",
        errors: errReport.errors,
      };
    }

    let submitHighlighted = false;
    let stepHighlighted = false;
    const topSubmit = buckets.submit[0];
    const topStep = buckets.continue[0] || buckets.next[0];

    if (topSubmit) {
      const btn = queryAllDeep(document, `[data-autopilot-btn-id="${topSubmit.id}"]`)[0];
      if (btn) {
        btn.style.outline = "3px solid #10b981";
        btn.style.boxShadow = "0 0 12px rgba(16, 185, 129, 0.75)";
        btn.setAttribute("data-autopilot-highlighted", "submit");
        try {
          btn.scrollIntoView({ behavior: "smooth", block: "center" });
        } catch (_) {}
        submitHighlighted = true;
      }
      return {
        highlightedInputs,
        submitHighlighted: true,
        stepHighlighted: false,
        highlightedKind: "final",
        submitText: topSubmit.text,
        highlightedButtonText: topSubmit.text,
        blockedByErrors: false,
        reason: `Final submission button '${topSubmit.text}' highlighted for human review (0 errors)`,
        errors: [],
      };
    }

    if (topStep) {
      const btn = queryAllDeep(document, `[data-autopilot-btn-id="${topStep.id}"]`)[0];
      if (btn) {
        btn.style.outline = "3px solid #2563eb";
        btn.style.boxShadow = "0 0 12px rgba(37, 99, 235, 0.55)";
        btn.setAttribute("data-autopilot-highlighted", "step");
        try {
          btn.scrollIntoView({ behavior: "smooth", block: "center" });
        } catch (_) {}
        stepHighlighted = true;
      }
      return {
        highlightedInputs,
        submitHighlighted: false,
        stepHighlighted: true,
        highlightedKind: "step",
        submitText: "",
        highlightedButtonText: topStep.text,
        blockedByErrors: false,
        reason: `Step button '${topStep.text}' highlighted (not final Submit)`,
        errors: [],
      };
    }

    return {
      highlightedInputs,
      submitHighlighted,
      stepHighlighted,
      highlightedKind: "none",
      submitText: "",
      highlightedButtonText: "",
      blockedByErrors: false,
      reason: "No submit or step button visible",
      errors: [],
    };
  }

  function _readFieldValueForVerify(el, host) {
    if (!el) return "";
    if (el.tagName === "SELECT") {
      return (el.options[el.selectedIndex]?.text || el.value || "").trim();
    }
    if (el.isContentEditable) {
      return (el.innerText || "").trim();
    }
    return String(el.value || "").trim();
  }

  async function verifyFieldHonest(uid, expectedValue) {
    await new Promise((r) => setTimeout(r, 400));
    const preEl = queryAllDeep(document, `[data-sja-uid="${uid}"]`)[0];
    if (preEl) {
      try {
        preEl.dispatchEvent(new Event("blur", { bubbles: true }));
      } catch (_) {}
    }
    await new Promise((r) => setTimeout(r, 200));

    const el = queryAllDeep(document, `[data-sja-uid="${uid}"]`)[0];
    if (!el) {
      return { ok: false, uid, actual: "", reason: "Element vanished after fill" };
    }

    const host = sjaHostByUid.get(uid) || findCustomHostElement(el);
    const actual = _readFieldValueForVerify(el, host);
    const expStr = String(expectedValue || "").trim();
    const expLow = expStr.toLowerCase();
    const actLow = actual.toLowerCase();
    const valMatch = Boolean(actual) && (actLow === expLow || actLow.includes(expLow) || expLow.includes(actLow));

    if (!valMatch) {
      return { ok: false, uid, actual, reason: `Expected '${expStr}', got '${actual || "(empty)"}'` };
    }

    if (host && "value" in host && host.value !== undefined) {
      const hostVal = String(host.value || "").trim().toLowerCase();
      if (!hostVal || (hostVal !== expLow && !hostVal.includes(expLow) && !expLow.includes(hostVal))) {
        return { ok: false, uid, actual: hostVal, reason: `Outer custom host <${host.tagName.toLowerCase()}> value mismatch: '${hostVal}'` };
      }
    }

    if ((el.getAttribute("aria-invalid") || "").toLowerCase() === "true") {
      return { ok: false, uid, actual, reason: "Field has aria-invalid='true'" };
    }

    const container = el.closest(".input-row, .form-group, .oj-form-control, .field-wrapper") || el.parentElement;
    if (container) {
      if (container.classList?.contains("input-row--invalid") || container.classList?.contains("oj-invalid")) {
        return { ok: false, uid, actual, reason: "Container retains invalid CSS class" };
      }
      const errNodes = container.querySelectorAll("[role='alert'], .input-row__validation, .oj-message-summary, .error, .err-msg, p, span");
      for (const node of errNodes) {
        if (!isElementVisible(node) || node.children.length > 1) continue;
        const txt = (node.innerText || "").replace(/\s+/g, " ").trim();
        if (txt && /\b(required|is required|invalid|enter a valid)\b/i.test(txt) && !/^fields marked with/i.test(txt)) {
          return { ok: false, uid, actual, reason: `Visible validation error: ${txt}` };
        }
      }
    }

    return { ok: true, uid, actual, reason: "" };
  }

  async function fillFieldStep1(el, value) {
    if (el.tagName === "SELECT") {
      const target = String(value || "").toLowerCase();
      const opt = Array.from(el.options).find(
        (o) => (o.text || "").trim().toLowerCase() === target || (o.text || "").trim().toLowerCase().includes(target)
      );
      if (!opt) return false;
      setNativeValue(el, opt.value);
      return true;
    }
    if (el.isContentEditable) {
      el.focus();
      el.innerText = String(value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("blur", { bubbles: true }));
      return true;
    }
    setNativeValue(el, String(value));
    return true;
  }

  async function fillFieldStep2(el, value) {
    if (el.tagName === "SELECT") {
      return fillFieldStep1(el, value);
    }
    try {
      el.focus();
      if (el.select) el.select();
      const ok = document.execCommand && document.execCommand("insertText", false, String(value));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.blur();
      return Boolean(ok);
    } catch (_) {
      return false;
    }
  }

  async function requestTrustedFill(url, fills) {
    if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      return await new Promise((resolve) => {
        chrome.runtime.sendMessage(
          { type: "EXECUTE_TRUSTED_FILL", payload: { url, fills } },
          (res) => resolve(res || { status: "error", results: [] })
        );
      });
    }
    try {
      const res = await fetch("http://127.0.0.1:8765/fill-trusted", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, fills }),
      });
      return await res.json();
    } catch (err) {
      return { status: "error", message: String(err), results: [] };
    }
  }

  async function fillFieldsWithLadder(items, startSteps = {}, trustedFillFn = null) {
    const reports = [];
    const failedUids = [];
    const url = window.location.href;

    for (const item of items || []) {
      const uid = item.uid || item.id;
      const value = item.value;
      const fieldType = item.field_type || item.type || "text";
      const el = queryAllDeep(document, `[data-sja-uid="${uid}"]`)[0];
      if (!el) {
        reports.push({ uid, ok: false, winning_step: 0, reason: "Stamped element missing" });
        failedUids.push(uid);
        continue;
      }

      const startAt = Number(startSteps[fieldType] || 1);
      let passed = false;
      let winningStep = 0;
      let lastReason = "";

      for (let step = startAt; step <= 3; step++) {
        if (step === 1) {
          await fillFieldStep1(el, value);
        } else if (step === 2) {
          await fillFieldStep2(el, value);
        } else {
          const fillPayload = [{ uid, value: String(value), is_combobox: Boolean(item.is_combobox) }];
          if (typeof trustedFillFn === "function") {
            await trustedFillFn(url, fillPayload);
          } else {
            await requestTrustedFill(url, fillPayload);
          }
        }
        const ver = await verifyFieldHonest(uid, value);
        if (ver.ok) {
          passed = true;
          winningStep = step;
          break;
        }
        lastReason = ver.reason;
      }

      const freshEl = queryAllDeep(document, `[data-sja-uid="${uid}"]`)[0];
      if (passed) {
        if (freshEl) {
          freshEl.removeAttribute("data-sja-failed");
          freshEl.style.outline = "2px solid #10b981";
        }
        reports.push({ uid, field_type: fieldType, ok: true, winning_step: winningStep, reason: "" });
      } else {
        if (freshEl) {
          freshEl.setAttribute("data-sja-failed", "true");
          freshEl.style.outline = "2px solid #f97316";
        }
        failedUids.push(uid);
        reports.push({ uid, field_type: fieldType, ok: false, winning_step: 0, reason: lastReason });
      }
    }

    window.__autopilotLastLadderReport = reports;
    const hl = highlightReviewState({ failedUids });
    return { reports, failedUids, highlight: hl, pageErrors: hl.errors || [] };
  }

  function setNativeValue(el, value) {
    const proto = el.tagName === "TEXTAREA"
      ? window.HTMLTextAreaElement.prototype
      : el.tagName === "SELECT"
      ? window.HTMLSelectElement.prototype
      : window.HTMLInputElement.prototype;

    const valueSetter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (valueSetter) {
      valueSetter.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  let debounceTimer = null;
  let badgeTimer = null;
  function scheduleBadgeRefresh(delayMs = 250) {
    if (badgeTimer) clearTimeout(badgeTimer);
    badgeTimer = setTimeout(() => {
      try {
        renderFieldBadges();
      } catch (_) {}
    }, delayMs);
  }

  function scheduleSnapshotBroadcast() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      try {
        const snap = buildPageSnapshot();
        window.__autopilotSnapshot = snap;
        renderFieldBadges(snap);
        if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
          chrome.runtime.sendMessage({ type: "PAGE_SNAPSHOT_UPDATED", snapshot: snap }).catch(() => {});
        }
      } catch (_) {}
    }, 500);
  }

  if (!window.__autopilotContentInitialized) {
    window.__autopilotContentInitialized = true;
    try {
      const origPush = history.pushState;
      history.pushState = function (...args) {
        const res = origPush.apply(this, args);
        scheduleSnapshotBroadcast();
        return res;
      };
      const origReplace = history.replaceState;
      history.replaceState = function (...args) {
        const res = origReplace.apply(this, args);
        scheduleSnapshotBroadcast();
        return res;
      };
      window.addEventListener("popstate", scheduleSnapshotBroadcast);
      window.addEventListener("scroll", () => requestAnimationFrame(() => renderFieldBadges()), { passive: true, capture: true });
      window.addEventListener("resize", () => requestAnimationFrame(() => renderFieldBadges()), { passive: true });
      document.addEventListener("input", () => scheduleBadgeRefresh(150), true);
      document.addEventListener("change", () => scheduleBadgeRefresh(150), true);
      if (document.documentElement) {
        const obs = new MutationObserver((mutations) => {
          const onlyOurOverlay = mutations.every((m) => m.target?.id === "sja-badge-overlay-host");
          if (!onlyOurOverlay) scheduleSnapshotBroadcast();
        });
        obs.observe(document.documentElement, { childList: true, subtree: true });
      }
      scheduleBadgeRefresh(300);
    } catch (_) {}
  }

  window.__AUTOPILOT_CONTENT__ = {
    queryAllDeep,
    isElementVisible,
    stampFields,
    buildPageSnapshot,
    renderFieldBadges,
    formatFieldBadgeInfo,
    sjaFieldStatusMap,
    scoreActionButtons,
    scanPageErrors,
    highlightReviewState,
    verifyFieldHonest,
    fillFieldsWithLadder,
    detectPlatform,
  };

  if (typeof chrome !== "undefined" && chrome.runtime?.onMessage) {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (msg.action === "GET_PAGE_SNAPSHOT" || msg.action === "SCRAPE_PORTAL") {
        const snap = buildPageSnapshot();
        snap.snapshot_id = msg.snapshot_id || "";
        snap.correlation_id = msg.correlation_id || "";
        snap.expected_tab_id = msg.expected_tab_id ?? null;
        window.__autopilotSnapshot = snap;
        renderFieldBadges(snap);
        sendResponse(snap);
        return true;
      }

      if (msg.action === "UPDATE_FIELD_BADGES") {
        if (msg.status === "ANALYZING") {
          const snap = buildPageSnapshot();
          for (const f of snap.fields || []) {
            sjaFieldStatusMap.set(f.question_id || f.uid, "ANALYZING");
          }
          const count = renderFieldBadges(snap);
          sendResponse({ ok: true, count });
          return true;
        }
        if (Array.isArray(msg.results)) {
          for (const r of msg.results) {
            if (r?.field_id && r?.status) {
              sjaFieldStatusMap.set(r.field_id, r.status);
            }
          }
          const count = renderFieldBadges();
          sendResponse({ ok: true, count });
          return true;
        }
        sendResponse({ ok: false });
        return true;
      }

      if (msg.action === "HIGHLIGHT_REVIEW_STATE") {
        const res = highlightReviewState(msg || {});
        sendResponse(res);
        return true;
      }

      if (msg.action === "FILL_FIELDS_LADDER") {
        fillFieldsWithLadder(msg.items || [], msg.startSteps || {})
          .then((out) => sendResponse(out))
          .catch((err) => sendResponse({ reports: [], failedUids: [], pageErrors: [{ message: String(err) }] }));
        return true;
      }

      if (msg.action === "FILL_FIELDS_FROM_DECISIONS") {
        const decisions = Array.isArray(msg.decisions) ? msg.decisions : [];
        const items = decisions
          .filter((d) => d?.browser_action?.action === "FILL" && d?.formatted_answer !== undefined)
          .map((d) => ({
            uid: d.field_id,
            question_id: d.field_id,
            value: String(d.formatted_answer ?? ""),
          }));
        fillFieldsWithLadder(items, {})
          .then((out) => {
            const results = (out.reports || []).map((rep) => ({
              event_type: "FIELD_EXECUTION_RESULT",
              request_id: msg.request_id || "",
              session_id: msg.session_id || "",
              application_id: msg.application_id || "",
              field_id: rep.question_id || rep.uid || "",
              injection_status: rep.ok ? "SUCCESS" : "FAILED",
              verification_status: rep.ok ? "VERIFIED" : "FAILED",
              actual_value: String(rep.actual_value || ""),
              validation_errors: rep.ok ? [] : [String(rep.reason || "Verification failed")],
            }));
            sendResponse({ ok: true, results, pageErrors: out.pageErrors || [] });
          })
          .catch((err) => sendResponse({ ok: false, results: [], error: String(err) }));
        return true;
      }

      if (msg.action === "CAPTURE_OVERLAY_DEBUG") {
        const dbg = window.__AUTOPILOT_CHAT_TURN__?.captureOverlayDebug?.() || { found: false };
        if (dbg.found) {
          sendResponse({ ...dbg, mode: "overlay" });
          return true;
        }
        const snap = buildPageSnapshot();
        const origFields = document.querySelectorAll("input, textarea, select");
        const clone = document.documentElement.cloneNode(true);
        const cloneFields = clone.querySelectorAll("input, textarea, select");
        for (let i = 0; i < Math.min(origFields.length, cloneFields.length); i++) {
          const orig = origFields[i];
          const cl = cloneFields[i];
          const t = (orig.type || "").toLowerCase();
          if (t === "checkbox" || t === "radio") {
            if (orig.checked) cl.setAttribute("checked", "");
            else cl.removeAttribute("checked");
          } else if (orig.tagName === "TEXTAREA") {
            cl.textContent = orig.value || "";
          } else if (orig.tagName === "SELECT") {
            Array.from(cl.options || []).forEach((o, oi) => {
              if (orig.options[oi]?.selected) o.setAttribute("selected", "");
              else o.removeAttribute("selected");
            });
          } else if (t !== "file" && t !== "password") {
            if (orig.value) cl.setAttribute("value", orig.value);
          }
        }
        clone.querySelectorAll("script, noscript, iframe").forEach((s) => s.remove());
        clone.querySelectorAll("svg").forEach((svg) => {
          if ((svg.outerHTML || "").length > 2000) svg.innerHTML = "";
        });
        let pageHtml = clone.outerHTML || "";
        if (pageHtml.length > 600 * 1024) {
          pageHtml = pageHtml.slice(0, 600 * 1024) + "\n<!-- truncated at 600KB -->";
        }
        const stampedFields = (snap.fields || []).map((f) => ({
          uid: f.uid || f.id,
          id: f.id,
          question_id: f.question_id,
          label: f.label,
          type: f.type,
          value: f.current_value,
          required: Boolean(f.required),
        }));
        const pageErrors = typeof scanPageErrors === "function" ? scanPageErrors() : [];
        const failedFieldsHtml = queryAllDeep(document, "[data-sja-failed='true'], [aria-invalid='true']")
          .slice(0, 12)
          .map((n) => (n.outerHTML || "").slice(0, 800));
        sendResponse({
          mode: "page_form",
          found: false,
          page_found: true,
          turn: null,
          html: "",
          page_html: pageHtml,
          page_snapshot: snap,
          stamped_fields: stampedFields,
          failed_fields_html: failedFieldsHtml,
          ladder_outcomes: window.__autopilotLastLadderReport || [],
          errors: pageErrors,
          timestamp: Date.now(),
        });
        return true;
      }

      if (msg.action === "INJECT_VALUES") {
        let filledCount = 0;
        for (const item of msg.resolved_fields || []) {
          const el = queryAllDeep(document, `[data-autopilot-id="${item.id}"]`)[0];
          if (!el) continue;

          if (el.type === "radio" || el.type === "checkbox") {
            if (!el.checked) el.click();
            if (el.parentElement) el.parentElement.style.outline = "2px solid #10b981";
            filledCount++;
            continue;
          }

          if (el.tagName === "SELECT") {
            const target = (item.value || "").toLowerCase();
            const opt = Array.from(el.options).find(
              (o) => o.text.toLowerCase().includes(target) || o.value.toLowerCase().includes(target)
            );
            if (opt) setNativeValue(el, opt.value);
          } else {
            setNativeValue(el, item.value);
          }
          el.style.outline = "2px solid #10b981";
          filledCount++;
        }
        sendResponse({ filledCount });
        return true;
      }
    });
  }
})();
