(() => {
  const SAVE_INTENT_RE = /\b(save|send|next|continue|submit|done)\b/i;
  const BLOCKED_BTN_RE = /\b(cancel|back|close|sign\s*in|log\s*in|discard|delete|remove|previous|dismiss)\b/i;
  const SHORT_CLICKABLE_RE = /^(save|send|next|continue|submit|done)$/i;

  const panelAppearanceTs = new WeakMap();

  function _recordMutationEl(el, ts) {
    if (!el || el.nodeType !== 1) return;
    panelAppearanceTs.set(el, ts);
  }

  function installOverlayObserver() {
    if (window.__autopilotOverlayObserverInstalled) return;
    window.__autopilotOverlayObserverInstalled = true;
    if (typeof window.__autopilotApplyClickTs !== "number") {
      window.__autopilotApplyClickTs = 0;
    }

    try {
      document.addEventListener(
        "click",
        (ev) => {
          const t = ev.target && ev.target.closest ? ev.target.closest("button, a, [role='button'], div, span") : null;
          const txt = ((t?.innerText || t?.value || t?.getAttribute?.("aria-label") || "") + "").trim();
          if (txt && txt.length <= 40 && /\b(apply|easy apply|quick apply)\b/i.test(txt)) {
            window.__autopilotApplyClickTs = Date.now();
          }
        },
        true
      );
    } catch (_) {}

    try {
      if (typeof MutationObserver !== "undefined" && document.documentElement) {
        const obs = new MutationObserver((mutations) => {
          const now = Date.now();
          for (const m of mutations) {
            if (m.type === "childList") {
              for (const n of m.addedNodes) {
                if (n.nodeType === 1) {
                  _recordMutationEl(n, now);
                  if (n.querySelectorAll) {
                    n.querySelectorAll("[role='dialog'], [aria-modal='true'], div, section, aside").forEach((ch) =>
                      _recordMutationEl(ch, now)
                    );
                  }
                }
              }
            } else if (m.type === "attributes" && m.target && m.target.nodeType === 1) {
              _recordMutationEl(m.target, now);
            }
          }
        });
        obs.observe(document.documentElement, {
          childList: true,
          subtree: true,
          attributes: true,
          attributeFilter: ["style", "class", "hidden", "aria-hidden"],
        });
      }
    } catch (_) {}
  }

  installOverlayObserver();

  function markApplyClicked() {
    window.__autopilotApplyClickTs = Date.now();
  }

  function queryAllDeep(root, selector, out = []) {
    if (!root) return out;
    try {
      const matched = root.querySelectorAll(selector);
      for (const n of matched) out.push(n);
    } catch (_) {}
    let allNodes = [];
    try {
      allNodes = root.querySelectorAll("*");
    } catch (_) {}
    for (const el of allNodes) {
      if (el.shadowRoot) queryAllDeep(el.shadowRoot, selector, out);
    }
    return out;
  }

  function isElementVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const s = window.getComputedStyle ? window.getComputedStyle(el) : null;
    if (s && (s.display === "none" || s.visibility === "hidden" || parseFloat(s.opacity || "1") === 0)) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function hasInteractiveControlsDeep(el) {
    const choiceInputs = queryAllDeep(el, "input[type='checkbox'], input[type='radio']");
    if (choiceInputs.length > 0) return true;
    const nativeHits = queryAllDeep(
      el,
      "input:not([type='hidden']):not([type='button']):not([type='submit']), textarea, select, [role='checkbox'], [role='radio'], [role='option'], [contenteditable='true']"
    );
    if (nativeHits.some((n) => isElementVisible(n))) {
      return true;
    }
    const customChoices = detectCustomChoiceGroups(el);
    return customChoices.length > 0;
  }

  function _looksLikeJobTileOrPageSection(el) {
    if (!el || el.nodeType !== 1) return true;
    if (el.matches("main, header, nav, footer, article, .srp-jobtuple-wrapper, .cust-job-tuple, .job-tile, .job-card, .gm-style")) {
      return true;
    }
    const cls = (typeof el.className === "string" ? el.className : "").toLowerCase();
    if (/(job-tile|jobtuple|job-card|job-details|map-container)/.test(cls)) return true;
    const txt = (el.innerText || "").slice(0, 1500);
    if (/\bSEE MORE JOBS\b/i.test(txt)) return true;
    if (/\bZoom In\b/i.test(txt) && /\bZoom Out\b/i.test(txt)) return true;
    if (/\bJOB DESCRIPTION\b/i.test(txt) && /\bRESPONSIBILITIES\b/i.test(txt) && /\bAPPLY NOW\b/i.test(txt)) return true;
    if (/\bPosted on\b/i.test(txt) && /\bTRENDING\b/i.test(txt)) return true;
    if (/Add .+ to my job selections/i.test(txt)) return true;
    return false;
  }

  function _isExplicitChatContainer(el) {
    const cls = (typeof el.className === "string" ? el.className : "").toLowerCase();
    const id = (el.id || "").toLowerCase();
    return (
      cls.includes("chatbot_drawer") ||
      id.includes("chatdrawer") ||
      id.includes("drawer") && cls.includes("chat") ||
      Boolean(el.querySelector(".chatbot_MessageContainer, .chatbot_DrawerContentWrapper, .multicheckboxes-container, .botMsg"))
    );
  }

  function _hasNormalLabelledFormInputsOutside(overlayEl) {
    const inputs = queryAllDeep(
      document,
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='checkbox']):not([type='radio']), textarea, select"
    ).filter((n) => isElementVisible(n) && (!overlayEl || !overlayEl.contains(n)));

    let labelledCount = 0;
    for (const inp of inputs) {
      if (inp.closest(".srp-jobtuple-wrapper, #bgDummyFields, #bgInputs, #pageNoise")) continue;
      const lbl = _findForLabel(inp) || inp.closest("label");
      const lblTxt = _cleanText(lbl?.innerText || lbl?.textContent || "");
      const hasMeta =
        Boolean(lblTxt) ||
        Boolean(inp.getAttribute("aria-label")) ||
        Boolean(inp.getAttribute("autocomplete")) ||
        inp.getAttribute("aria-required") === "true" ||
        (inp.type || "").toLowerCase() === "email" ||
        (inp.type || "").toLowerCase() === "tel";
      if (hasMeta) labelledCount++;
    }
    return labelledCount > 0;
  }

  function findActiveOverlay(root = document) {
    const allEls = queryAllDeep(root, "*");
    const candidates = [];
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 800;
    const applyTs = Number(window.__autopilotApplyClickTs || 0);

    allEls.forEach((el, domIdx) => {
      if (!el.getBoundingClientRect || el.tagName === "HTML" || el.tagName === "BODY") return;
      const s = window.getComputedStyle(el);
      if (s.display === "none" || s.visibility === "hidden" || parseFloat(s.opacity || "1") === 0) return;
      const r = el.getBoundingClientRect();
      const big = r.width > 240 && r.height > 160;
      if (!big) return;

      const isDialog = el.matches("[role='dialog'], [aria-modal='true']");
      const isFixed = s.position === "fixed";
      if (!isDialog && !isFixed) return;

      // Reject large page sections covering almost the whole viewport unless strict modal/chat drawer
      const isExplicitChat = _isExplicitChatContainer(el);
      if (r.width >= vw * 0.85 && r.height >= vh * 0.85 && !el.matches("[aria-modal='true']") && !isExplicitChat) {
        return;
      }
      if (r.width >= vw * 0.78 && !isDialog && !isExplicitChat) return;

      if (_looksLikeJobTileOrPageSection(el)) return;

      // If Apply click timestamp was observed, require fixed non-dialog panels to have appeared after Apply click
      if (applyTs > 0 && isFixed && !isDialog && !isExplicitChat) {
        const seenAt = panelAppearanceTs.get(el) || 0;
        if (seenAt > 0 && seenAt < applyTs - 100) return;
        if (seenAt === 0 && !el.getAttribute("data-autopilot-active-overlay")) return;
      }

      if (!hasInteractiveControlsDeep(el)) return;

      // Normal labelled form inputs on page take precedence over non-chat popups
      if (!isDialog && !isExplicitChat && _hasNormalLabelledFormInputsOutside(el)) {
        return;
      }
      // If inside candidate itself it is a multi-field labelled page form (not a chat turn)
      if (!isExplicitChat) {
        const labelledTexts = queryAllDeep(
          el,
          "input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([type='submit']):not([type='button']), select"
        ).filter((n) => isElementVisible(n) && (_findForLabel(n) || n.getAttribute("autocomplete") || (n.type || "").toLowerCase() === "email"));
        if (labelledTexts.length >= 2 || (labelledTexts.length === 1 && !el.matches("[role='dialog'][aria-modal='true']") && _hasNormalLabelledFormInputsOutside(null))) {
          return;
        }
      }

      const z = parseInt(s.zIndex || "0", 10);
      candidates.push({
        el,
        z: Number.isNaN(z) ? (isDialog ? 100 : 10) : z,
        explicitBonus: isExplicitChat ? 1 : 0,
        domIdx,
        area: r.width * r.height,
      });
    });

    if (candidates.length === 0) return null;
    candidates.sort((a, b) => {
      if (b.explicitBonus !== a.explicitBonus) return b.explicitBonus - a.explicitBonus;
      if (b.z !== a.z) return b.z - a.z;
      if (b.el.contains && a.el.contains(b.el)) return 1;
      if (a.el.contains && b.el.contains(a.el)) return -1;
      return b.domIdx - a.domIdx;
    });
    return candidates[0].el;
  }

  function _cleanText(txt) {
    return (txt || "").replace(/\s+/g, " ").trim();
  }

  function _findForLabel(el, scopeRoot = null) {
    if (!el) return null;
    if (el.id) {
      const targetId = String(el.id);
      const roots = [];
      if (scopeRoot) roots.push(scopeRoot);
      const rootNode = el.getRootNode ? el.getRootNode() : document;
      if (rootNode && !roots.includes(rootNode)) roots.push(rootNode);
      if (!roots.includes(document)) roots.push(document);
      for (const r of roots) {
        const labels = queryAllDeep(r, "label");
        for (const lbl of labels) {
          if (lbl.htmlFor === targetId) return lbl;
        }
      }
    }
    return el.closest ? el.closest("label") : null;
  }

  function _markerShapeForRow(rowEl, nativeInput) {
    if (nativeInput) {
      if ((nativeInput.type || "").toLowerCase() === "radio") return "round";
      if ((nativeInput.type || "").toLowerCase() === "checkbox") return "square";
    }
    const role = (rowEl.getAttribute?.("role") || "").toLowerCase();
    if (role === "radio") return "round";
    if (role === "checkbox") return "square";

    const descendants = queryAllDeep(rowEl, "span, div, i, b");
    for (const d of descendants) {
      const r = d.getBoundingClientRect();
      if (r.width >= 10 && r.width <= 32 && r.height >= 10 && r.height <= 32) {
        const st = window.getComputedStyle(d);
        const br = (st.borderRadius || "").trim();
        const hasBox =
          parseFloat(st.borderWidth || "0") > 0 ||
          parseFloat(st.borderTopWidth || "0") > 0 ||
          (st.backgroundColor && st.backgroundColor !== "rgba(0, 0, 0, 0)");
        if (hasBox || br) {
          if (br.includes("%") && parseFloat(br) >= 40) return "round";
          if (parseFloat(br) >= r.width / 2 - 1 && r.width <= 26) return "round";
          return "square";
        }
      }
    }
    return "unknown";
  }

  function detectCustomChoiceGroups(overlay) {
    const groups = [];
    const seenContainers = new Set();
    const containers = queryAllDeep(overlay, "div, ul, fieldset, section, form");

    for (const container of containers) {
      if (seenContainers.has(container)) continue;
      if (!isElementVisible(container)) continue;

      const children = Array.from(container.children).filter((ch) => isElementVisible(ch));
      if (children.length < 2) continue;

      const optionRows = [];
      for (const ch of children) {
        if (ch.matches("button, h1, h2, h3, h4, p, legend")) continue;
        const txt = _cleanText(ch.innerText);
        if (!txt || txt.length > 80) continue;
        if (SAVE_INTENT_RE.test(txt) && txt.length < 20) continue;

        const hiddenInput = ch.querySelector("input[type='checkbox'], input[type='radio']");
        const ariaCtrl = ch.matches("[role='checkbox'], [role='radio'], [role='option']")
          ? ch
          : ch.querySelector("[role='checkbox'], [role='radio'], [role='option']");

        const st = window.getComputedStyle(ch);
        let hasMarkerBox = false;
        for (const d of ch.querySelectorAll("span, div, i")) {
          const dr = d.getBoundingClientRect();
          if (dr.width >= 10 && dr.width <= 32 && dr.height >= 10 && dr.height <= 32) {
            const dst = window.getComputedStyle(d);
            if (parseFloat(dst.borderWidth || "0") > 0 || parseFloat(dst.borderTopWidth || "0") > 0) {
              hasMarkerBox = true;
              break;
            }
          }
        }

        if (hiddenInput || ariaCtrl || hasMarkerBox) {
          optionRows.push({
            clickEl: ch,
            inputEl: hiddenInput || ariaCtrl || null,
            text: txt,
            shape: _markerShapeForRow(ch, hiddenInput || ariaCtrl),
          });
        }
      }

      if (optionRows.length >= 2) {
        // Ensure we don't wrap another candidate group
        const tagSignature = children.map((c) => c.tagName).join(",");
        if (tagSignature) {
          seenContainers.add(container);
          groups.push({ container, rows: optionRows });
        }
      }
    }
    return groups;
  }

  function _readOptionCheckState(clickEl, inputEl) {
    try {
      if (inputEl && inputEl.tagName === "INPUT") {
        return Boolean(inputEl.checked);
      }
      const aria = (inputEl?.getAttribute("aria-checked") || clickEl?.getAttribute("aria-checked") || "").toLowerCase();
      if (aria === "true") return true;
      const cls = `${clickEl?.className || ""} ${inputEl?.className || ""}`.toLowerCase();
      if (/\b(checked|selected|active|is-selected)\b/.test(cls)) return true;
    } catch (_) {}
    return false;
  }

  function _collectNonControlQuestionCandidates(overlay, excludeSet, anchorEl) {
    const nodes = queryAllDeep(overlay, "p, div, span, h1, h2, h3, h4, label, legend");
    const anchorRect = anchorEl ? anchorEl.getBoundingClientRect() : null;
    const candidates = [];

    nodes.forEach((n, idx) => {
      if (!isElementVisible(n)) return;
      if (excludeSet.has(n)) return;
      for (const ex of excludeSet) {
        if (ex.contains(n) || n.contains(ex)) return;
      }
      // Only take leaf-like text blocks to avoid whole-chat-transcript concatenation
      const childBlocks = Array.from(n.children).filter(
        (c) => !["BR", "STRONG", "B", "EM", "SPAN", "SMALL"].includes(c.tagName)
      );
      if (childBlocks.length > 1) return;

      const txt = _cleanText(n.innerText);
      if (!txt || txt.length < 3 || txt.length > 350) return;
      if (/^\d+\s*characters?\s*(left|max)/i.test(txt)) return;
      if (/^write your answer here$/i.test(txt)) return;
      if (/^bot$|^you$/i.test(txt)) return;
      if (SAVE_INTENT_RE.test(txt) && txt.length <= 20) return;
      if (BLOCKED_BTN_RE.test(txt) && txt.length <= 20) return;

      // Must be an authentic non-control text element
      if (
        n.matches(
          "button, input, select, textarea, [role='button'], [role='option'], [role='radio'], [role='checkbox'], [data-autopilot-turn-btn]"
        ) ||
        n.closest(".sendMsgbtn_container, .footerWrapper")
      ) {
        return;
      }

      const r = n.getBoundingClientRect();
      if (anchorRect && r.top > anchorRect.top + 8) return; // Below first control -> skip

      candidates.push({ el: n, text: txt, top: r.top, bottom: r.bottom, idx });
    });

    if (candidates.length === 0) return "";
    // Pick the text block closest above anchorEl (highest bottom / latest before control)
    candidates.sort((a, b) => {
      if (Math.abs(a.bottom - b.bottom) > 6) return b.bottom - a.bottom;
      return b.idx - a.idx;
    });
    return candidates[0].text;
  }

  function _extractConstraintsForControl(el, questionText, fieldType) {
    const qLow = (questionText || "").toLowerCase();
    const minAttr = el?.getAttribute?.("min");
    const maxAttr = el?.getAttribute?.("max");
    const maxLenAttr = el?.getAttribute?.("maxlength");
    const stepAttr = el?.getAttribute?.("step");

    let maxChars = maxLenAttr && !Number.isNaN(Number(maxLenAttr)) ? Number(maxLenAttr) : null;
    if (maxChars === null && el) {
      const nearText = _cleanText(el.parentElement?.innerText || "") + " " + qLow;
      const m =
        nearText.match(/(\d+)\s*characters?\s*left/i) ||
        nearText.match(/max(?:imum)?\s*(\d+)\s*characters?/i) ||
        nearText.match(/max\s*(\d+)\s*chars?/i);
      if (m) maxChars = Number(m[1]);
    }

    const integerOnly =
      fieldType === "number" &&
      (!stepAttr || stepAttr === "1" || /^\d+$/.test(stepAttr));

    const out = {
      min: minAttr !== null && minAttr !== "" && !Number.isNaN(Number(minAttr)) ? Number(minAttr) : null,
      max: maxAttr !== null && maxAttr !== "" && !Number.isNaN(Number(maxAttr)) ? Number(maxAttr) : null,
      max_chars: maxChars,
      integer_only: Boolean(integerOnly),
    };

    if (fieldType === "multi_choice") {
      const multiPrompt = /\b(all that apply|select all|multiple|choose all|check all)\b/i.test(qLow);
      out.pick = multiPrompt ? "multiple" : "exactly_one";
    }
    return out;
  }

  function _isOverlayBtnDisabled(el, overlay) {
    if (!el) return true;
    const cs = window.getComputedStyle(el);
    if (cs.pointerEvents === "none") return true;
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const clsLow = (typeof cur.className === "string" ? cur.className : "").toLowerCase();
      if (
        Boolean(cur.disabled) ||
        (cur.getAttribute && (cur.getAttribute("aria-disabled") || "").toLowerCase() === "true") ||
        (cur.classList && cur.classList.contains("disabled")) ||
        /\bdisabled\b/.test(clsLow) ||
        clsLow.includes("--disabled")
      ) {
        return true;
      }
      if (overlay && cur === overlay) break;
      cur = cur.parentElement;
    }
    return false;
  }

  function _scoreOverlayButtons(overlay) {
    const rawSet = new Set(
      queryAllDeep(
        overlay,
        "button, input[type='submit'], input[type='button'], [role='button'], [tabindex], [class*='save' i], [class*='send' i], [class*='submit' i]"
      )
    );
    queryAllDeep(overlay, "div, span, a").forEach((el) => {
      if (el.children.length <= 1) {
        const t = _cleanText(el.innerText || "");
        if (SHORT_CLICKABLE_RE.test(t)) rawSet.add(el);
      }
    });

    const rawList = Array.from(rawSet).filter((b) => {
      const st = window.getComputedStyle(b);
      if (st.display === "none" || st.visibility === "hidden") return false;
      const r = b.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return false;
      const txt = _cleanText(b.innerText || b.value || b.getAttribute("aria-label") || "");
      return Boolean(txt) && txt.length <= 45;
    });

    // Prefer innermost clickable descendant when a wrapper div (e.g. .send.disabled) wraps .sendMsg[tabindex]
    const btns = rawList.filter((b) => {
      const bTxt = _cleanText(b.innerText || b.value || b.getAttribute("aria-label") || "");
      return !rawList.some((other) => {
        if (other === b || !b.contains(other)) return false;
        const oTxt = _cleanText(other.innerText || other.value || other.getAttribute("aria-label") || "");
        return oTxt === bTxt;
      });
    });

    const result = [];
    btns.forEach((b, idx) => {
      const st = window.getComputedStyle(b);
      const r = b.getBoundingClientRect();
      const txt = _cleanText(b.innerText || b.value || b.getAttribute("aria-label") || "");
      const bid = b.getAttribute("data-autopilot-turn-btn") || `turn-btn-${idx}`;
      b.setAttribute("data-autopilot-turn-btn", bid);

      const disabledFlag = _isOverlayBtnDisabled(b, overlay);
      let intent = "action";
      if (BLOCKED_BTN_RE.test(txt)) intent = "blocked";
      else if (/\bsave\b|\bsend\b|\bnext\b|\bcontinue\b|\bsubmit\b|\bdone\b/i.test(txt)) intent = "step_save";

      result.push({
        id: bid,
        text: txt,
        intent,
        enabled: !disabledFlag,
        top: r.top,
        width: r.width,
        bgColor: st.backgroundColor || "",
        opacity: st.opacity || "1",
      });
    });

    // Prefer lowest, widest step_save button first
    result.sort((a, b) => {
      if (a.intent === "step_save" && b.intent !== "step_save") return -1;
      if (b.intent === "step_save" && a.intent !== "step_save") return 1;
      if (Math.abs(b.top - a.top) > 10) return b.top - a.top;
      return b.width - a.width;
    });
    return result;
  }

  function _fnv1aHash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0).toString(16).padStart(8, "0");
  }

  function _collectNativeChoiceGroups(overlay) {
    const inputs = queryAllDeep(overlay, "input[type='checkbox'], input[type='radio']");
    if (inputs.length === 0) return [];
    const byContainer = new Map();
    for (const inp of inputs) {
      const cont =
        inp.closest(".multicheckboxes-container, .singleselect-radiobutton-container, [role='radiogroup'], [role='group'], fieldset, ul") ||
        inp.parentElement;
      if (!cont) continue;
      if (!byContainer.has(cont)) byContainer.set(cont, []);
      byContainer.get(cont).push(inp);
    }

    const groups = [];
    for (const [container, grpInputs] of byContainer.entries()) {
      const rows = grpInputs.map((inp) => {
        const lbl = _findForLabel(inp, overlay);
        const parentEl = inp.parentElement;
        const wrapRow =
          !lbl &&
          parentEl &&
          parentEl !== container &&
          !parentEl.matches(".multicheckboxes-container, .singleselect-radiobutton-container, [role='radiogroup'], [role='group'], fieldset, ul, form")
            ? parentEl
            : null;
        const wrapTxt = wrapRow ? _cleanText(wrapRow.innerText || wrapRow.textContent || "") : "";
        const attrVal = inp.getAttribute("value") || "";
        const txt = _cleanText(
          (lbl ? (lbl.innerText || lbl.textContent) : "") ||
            inp.getAttribute("aria-label") ||
            (wrapTxt && wrapTxt.length <= 80 ? wrapTxt : "") ||
            attrVal
        );
        return {
          clickEl: lbl || (wrapRow && wrapTxt ? wrapRow : inp),
          inputEl: inp,
          labelEl: lbl,
          text: txt,
          shape: (inp.type || "").toLowerCase() === "radio" ? "round" : "square",
        };
      }).filter((r) => Boolean(r.text));
      if (rows.length > 0) {
        groups.push({ container, rows });
      }
    }
    return groups;
  }

  function readCurrentChatTurn(overlayEl = null) {
    const overlay = overlayEl || findActiveOverlay(document);
    if (!overlay) return null;

    overlay.setAttribute("data-autopilot-active-overlay", "true");
    queryAllDeep(overlay, "[data-autopilot-turn-opt], [data-autopilot-turn-opt-input], [data-autopilot-turn-ctrl]").forEach((n) => {
      n.removeAttribute("data-autopilot-turn-opt");
      n.removeAttribute("data-autopilot-turn-opt-input");
      n.removeAttribute("data-autopilot-turn-ctrl");
    });

    const excludeSet = new Set();

    // 1. Collect native input[type=checkbox|radio] groups (even if input is hidden, linked via label.htmlFor === input.id)
    // and custom ARIA/marker choice groups; pick bottom-most/latest group if both exist
    const nativeGroups = _collectNativeChoiceGroups(overlay);
    const customGroups = detectCustomChoiceGroups(overlay);
    const activeNative = nativeGroups.length > 0 ? nativeGroups[nativeGroups.length - 1] : null;
    const activeCustom = customGroups.length > 0 ? customGroups[customGroups.length - 1] : null;

    let activeGroup = activeNative || activeCustom;
    if (activeNative && activeCustom) {
      const rel = activeNative.container.compareDocumentPosition(activeCustom.container);
      if (rel & Node.DOCUMENT_POSITION_FOLLOWING) {
        activeGroup = activeCustom;
      }
    }

    let field = null;
    if (activeGroup) {
      excludeSet.add(activeGroup.container);
      activeGroup.rows.forEach((r) => {
        excludeSet.add(r.clickEl);
        if (r.inputEl) excludeSet.add(r.inputEl);
        if (r.labelEl) excludeSet.add(r.labelEl);
      });

      const roundCount = activeGroup.rows.filter((r) => r.shape === "round").length;
      const squareCount = activeGroup.rows.filter((r) => r.shape === "square").length;
      const fieldType = roundCount >= squareCount && roundCount > 0 ? "single_choice" : "multi_choice";

      const question = _collectNonControlQuestionCandidates(overlay, excludeSet, activeGroup.container);
      const options = activeGroup.rows.map((row, idx) => {
        const oid = `o${idx + 1}`;
        row.clickEl.setAttribute("data-autopilot-turn-opt", oid);
        if (row.inputEl) row.inputEl.setAttribute("data-autopilot-turn-opt-input", oid);
        return {
          id: oid,
          option_id: oid,
          text: row.text,
          checked: _readOptionCheckState(row.clickEl, row.inputEl),
        };
      });

      field = {
        field_id: "t1",
        id: "t1",
        question_id: "t1",
        type: fieldType,
        field_type: fieldType,
        question,
        question_text: question,
        label: question,
        options,
        constraints: _extractConstraintsForControl(activeGroup.container, question, fieldType),
        current_value: options.filter((o) => o.checked).map((o) => o.text).join(", "),
      };
    }

    // 2. Otherwise check native <select> or text/number/contenteditable input inside overlay (bottom-most active control)
    if (!field) {
      const inputs = queryAllDeep(
        overlay,
        "select, textarea, input[type='text'], input[type='number'], input[type='email'], input[type='tel'], input:not([type]), [contenteditable='true']"
      ).filter((el) => isElementVisible(el) && !el.disabled && !el.readOnly);

      if (inputs.length > 0) {
        const ctrl = inputs[inputs.length - 1];
        ctrl.setAttribute("data-autopilot-turn-ctrl", "t1");
        excludeSet.add(ctrl);

        const tag = ctrl.tagName.toLowerCase();
        const rawType = (ctrl.type || "").toLowerCase();
        const qText = _collectNonControlQuestionCandidates(overlay, excludeSet, ctrl) || _cleanText(ctrl.getAttribute("placeholder") || ctrl.getAttribute("aria-label") || "");

        let fieldType = "short_text";
        let options = [];
        if (tag === "select") {
          fieldType = "single_choice";
          options = Array.from(ctrl.options)
            .filter((o) => _cleanText(o.text) && !/^select/i.test(_cleanText(o.text)))
            .map((o, idx) => ({
              id: `o${idx + 1}`,
              option_id: `o${idx + 1}`,
              text: _cleanText(o.text),
              value: o.value,
              checked: Boolean(o.selected),
            }));
        } else if (
          rawType === "number" ||
          ctrl.getAttribute("inputmode") === "numeric" ||
          /\b(how many years|years of experience|in years|numeric|whole number)\b/i.test(qText)
        ) {
          fieldType = "number";
        } else if (tag === "textarea" || ctrl.isContentEditable || (ctrl.getAttribute("maxlength") && Number(ctrl.getAttribute("maxlength")) > 100)) {
          fieldType = "long_text";
        }

        const curVal =
          tag === "select"
            ? _cleanText(ctrl.options[ctrl.selectedIndex]?.text || "")
            : _cleanText(ctrl.isContentEditable ? ctrl.innerText : ctrl.value);

        field = {
          field_id: "t1",
          id: "t1",
          question_id: "t1",
          type: fieldType,
          field_type: fieldType,
          question: qText,
          question_text: qText,
          label: qText,
          options,
          constraints: _extractConstraintsForControl(ctrl, qText, fieldType),
          current_value: curVal,
        };
      }
    }

    // 3. No controls left? Still capture message/status text inside overlay for completion/error checking
    const buttons = _scoreOverlayButtons(overlay);
    const overlayText = _cleanText(overlay.innerText).slice(0, 1200);
    if (!field) {
      return {
        stage: "chat_turn",
        scope: "overlay",
        scope_summary: "Scope: overlay (0 controls)",
        turn_signature: _fnv1aHash(overlayText),
        fields: [],
        buttons,
        overlay_text: overlayText,
      };
    }

    const optPart = (field.options || []).map((o) => o.text).join("|");
    const turnSig = _fnv1aHash(`${field.type}::${field.question}::${optPart}`);
    const scopeDetail =
      field.options && field.options.length > 0
        ? `Scope: overlay (${field.options.length} options)`
        : `Scope: overlay (1 ${field.type} field)`;

    return {
      stage: "chat_turn",
      scope: "overlay",
      scope_summary: scopeDetail,
      turn_signature: turnSig,
      fields: [field],
      buttons,
      overlay_text: overlayText,
    };
  }

  function clickTurnOption(optId) {
    const row = queryAllDeep(document, `[data-autopilot-turn-opt="${optId}"]`)[0];
    if (!row) return { ok: false, reason: `Option ${optId} element not found` };
    try {
      row.scrollIntoView({ behavior: "instant", block: "center" });
    } catch (_) {}
    row.click();
    return { ok: true };
  }

  function verifyTurnOption(optId) {
    const row = queryAllDeep(document, `[data-autopilot-turn-opt="${optId}"]`)[0];
    const inp = queryAllDeep(document, `[data-autopilot-turn-opt-input="${optId}"]`)[0] || row?.querySelector("input[type='radio'], input[type='checkbox']");
    return _readOptionCheckState(row, inp);
  }

  function setTurnTextValue(value) {
    const ctrl = queryAllDeep(document, `[data-autopilot-turn-ctrl="t1"]`)[0];
    if (!ctrl) return { ok: false, reason: "Turn control t1 not found" };
    if (ctrl.tagName === "SELECT") {
      const targetLow = _cleanText(value).toLowerCase();
      const opt = Array.from(ctrl.options).find(
        (o) => _cleanText(o.text).toLowerCase() === targetLow || _cleanText(o.text).toLowerCase().includes(targetLow)
      );
      if (!opt) return { ok: false, reason: `Select option '${value}' not found` };
      ctrl.value = opt.value;
      ctrl.dispatchEvent(new Event("input", { bubbles: true }));
      ctrl.dispatchEvent(new Event("change", { bubbles: true }));
      return { ok: true, actual: _cleanText(ctrl.options[ctrl.selectedIndex]?.text || "") };
    }

    if (ctrl.isContentEditable) {
      ctrl.focus();
      ctrl.innerText = String(value);
      ctrl.dispatchEvent(new Event("input", { bubbles: true }));
      return { ok: true, actual: _cleanText(ctrl.innerText) };
    }

    const proto =
      ctrl.tagName === "TEXTAREA"
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(ctrl, String(value));
    else ctrl.value = String(value);
    ctrl.dispatchEvent(new Event("input", { bubbles: true }));
    ctrl.dispatchEvent(new Event("change", { bubbles: true }));
    ctrl.dispatchEvent(new Event("blur", { bubbles: true }));
    return { ok: true, actual: _cleanText(ctrl.value) };
  }

  function verifyTurnTextValue(expected) {
    const ctrl = queryAllDeep(document, `[data-autopilot-turn-ctrl="t1"]`)[0];
    if (!ctrl) return { ok: false, actual: "" };
    const actual =
      ctrl.tagName === "SELECT"
        ? _cleanText(ctrl.options[ctrl.selectedIndex]?.text || "")
        : _cleanText(ctrl.isContentEditable ? ctrl.innerText : ctrl.value);
    const expLow = _cleanText(expected).toLowerCase();
    const actLow = actual.toLowerCase();
    const ok = Boolean(actual) && (actLow === expLow || actLow.includes(expLow) || expLow.includes(actLow));
    return { ok, actual };
  }

  function readOverlayErrors(overlayEl = null) {
    const overlay = overlayEl || findActiveOverlay(document);
    if (!overlay) return [];
    const msgs = [];
    const nodes = queryAllDeep(overlay, "[role='alert'], .error, .error-msg, .err-msg, p, span, div");
    for (const n of nodes) {
      if (!isElementVisible(n) || n.children.length > 1) continue;
      const cls = (n.className || "").toLowerCase();
      const st = window.getComputedStyle(n);
      const col = st.color || "";
      const isRed = /^rgba?\(\s*(1[6-9]\d|2\d\d)\s*,\s*\d{1,2}\s*,\s*\d{1,2}/.test(col);
      const isErr = isRed || /\b(error|invalid|required|warning|err)\b/.test(cls) || n.getAttribute("role") === "alert";
      if (!isErr) continue;
      const txt = _cleanText(n.innerText);
      if (txt && txt.length >= 3 && txt.length <= 200 && !msgs.includes(txt)) {
        msgs.push(txt);
      }
    }
    return msgs;
  }

  function captureOverlayDebug() {
    const overlay = findActiveOverlay(document);
    const turn = readCurrentChatTurn(overlay);
    if (!overlay) {
      return { found: false, turn: null, html: "", errors: [] };
    }
    const clone = overlay.cloneNode(true);
    clone.querySelectorAll("script").forEach((s) => s.remove());
    let html = clone.outerHTML || "";
    if (html.length > 200 * 1024) {
      html = html.slice(0, 200 * 1024) + "\n<!-- truncated at 200KB -->";
    }
    return {
      found: true,
      turn,
      html,
      errors: readOverlayErrors(overlay),
      timestamp: Date.now(),
    };
  }

  function getSaveButtonState(bid, initBg, initOp) {
    const el = queryAllDeep(document, `[data-autopilot-turn-btn="${bid}"]`)[0];
    if (!el) return { exists: false };
    const overlay = findActiveOverlay(document) || el.closest("[data-autopilot-active-overlay='true']");
    const disabled = _isOverlayBtnDisabled(el, overlay);
    return {
      exists: true,
      enabled: !disabled,
      text: _cleanText(el.innerText || el.value || ""),
    };
  }

  function clickTurnButton(bid) {
    const el = queryAllDeep(document, `[data-autopilot-turn-btn="${bid}"]`)[0];
    if (!el) return { ok: false };
    try { el.scrollIntoView({ behavior: "instant", block: "center" }); } catch (_) {}
    el.click();
    return { ok: true };
  }

  window.__AUTOPILOT_CHAT_TURN__ = {
    queryAllDeep,
    findActiveOverlay,
    markApplyClicked,
    readCurrentChatTurn,
    clickTurnOption,
    verifyTurnOption,
    setTurnTextValue,
    verifyTurnTextValue,
    getSaveButtonState,
    clickTurnButton,
    readOverlayErrors,
    captureOverlayDebug,
  };
})();
