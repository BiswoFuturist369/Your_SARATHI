// Sarathi Sahayak Citizen App Client Logic
(function () {
  const params = new URLSearchParams(window.location.search);
  const queryApi = params.get("api");
  if (queryApi !== null) {
    try { localStorage.setItem("sarathi_api_base", queryApi.replace(/\/+$/, "")); } catch (_) {}
  }
  const savedApi = (() => {
    try { return localStorage.getItem("sarathi_api_base") || ""; } catch (_) { return ""; }
  })();
  const API_BASE = ((window.SARATHI_API_BASE || "").trim() || savedApi).replace(/\/+$/, "");
  const apiUrl = (path) => `${API_BASE}${path}`;

  const state = {
    sessionId: null,
    citizens: [],
    activeCitizen: null,
    language: "en",
    ttsEnabled: true,
    isWorking: false,
    pendingProposal: null,
    showPreview: false,
    recognition: null,
    listening: false,
  };

  const el = {
    citizenSelect: document.getElementById("citizenSelect"),
    langSelect: document.getElementById("langSelect"),
    ttsToggleBtn: document.getElementById("ttsToggleBtn"),
    stopBtn: document.getElementById("stopBtn"),
    tabChatBtn: document.getElementById("tabChatBtn"),
    tabAuditBtn: document.getElementById("tabAuditBtn"),
    tabChatPanel: document.getElementById("tabChatPanel"),
    tabAuditPanel: document.getElementById("tabAuditPanel"),
    citizenBanner: document.getElementById("citizenBanner"),
    chatFeed: document.getElementById("chatFeed"),
    timelineCard: document.getElementById("timelineCard"),
    timelineTitle: document.getElementById("timelineTitle"),
    timelineSteps: document.getElementById("timelineSteps"),
    previewToggleBtn: document.getElementById("previewToggleBtn"),
    livePreviewImg: document.getElementById("livePreviewImg"),
    confirmationCard: document.getElementById("confirmationCard"),
    confirmHeading: document.getElementById("confirmHeading"),
    confirmItems: document.getElementById("confirmItems"),
    confirmBtn: document.getElementById("confirmBtn"),
    cancelBtn: document.getElementById("cancelBtn"),
    resultCard: document.getElementById("resultCard"),
    resultHeading: document.getElementById("resultHeading"),
    resultMeta: document.getElementById("resultMeta"),
    downloadReceiptLink: document.getElementById("downloadReceiptLink"),
    micBtn: document.getElementById("micBtn"),
    micLabel: document.getElementById("micLabel"),
    chatForm: document.getElementById("chatForm"),
    chatInput: document.getElementById("chatInput"),
    verifyBtn: document.getElementById("verifyBtn"),
    exportAuditLink: document.getElementById("exportAuditLink"),
    verifyBanner: document.getElementById("verifyBanner"),
    auditList: document.getElementById("auditList"),
    tamperBtn: document.getElementById("tamperBtn"),
  };

  // Register PWA service worker
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js").catch(() => {});
  }

  function speakText(text) {
    if (!state.ttsEnabled || !("speechSynthesis" in window) || !text) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      const langCodes = { en: "en-IN", hi: "hi-IN", or: "or-IN" };
      utter.lang = langCodes[state.language] || "en-IN";
      utter.rate = 0.96;
      window.speechSynthesis.speak(utter);
    } catch (_) {}
  }

  function appendBubble(role, text) {
    const div = document.createElement("div");
    div.className = `bubble ${role}`;
    div.textContent = text;
    el.chatFeed.appendChild(div);
    el.chatFeed.scrollTop = el.chatFeed.scrollHeight;
  }

  function setWorking(working) {
    state.isWorking = working;
    el.stopBtn.classList.toggle("hidden", !working);
  }

  function renderCitizenBanner() {
    if (!state.activeCitizen) return;
    const vehs = (state.activeCitizen.vehicles || []).map((v) => v.reg_no).join(", ") || "None";
    el.citizenBanner.innerHTML =
      `<span><strong>Citizen:</strong> ${state.activeCitizen.display_label}</span>` +
      `<span><strong>Cap:</strong> Rs. ${state.activeCitizen.max_txn_amount_inr.toLocaleString()}</span>`;
  }

  async function initSession(citizenId) {
    const resp = await fetch(apiUrl("/session"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ citizen_id: citizenId }),
    });
    const data = await resp.json();
    state.sessionId = data.session_id;
    state.activeCitizen = data.citizen;
    renderCitizenBanner();
    el.exportAuditLink.href = apiUrl(`/audit/export?session_id=${encodeURIComponent(state.sessionId)}`);
    el.confirmationCard.classList.add("hidden");
    el.resultCard.classList.add("hidden");
    state.pendingProposal = null;
  }

  async function loadCitizens() {
    const resp = await fetch(apiUrl("/citizens"));
    const data = await resp.json();
    state.citizens = data.citizens || [];
    el.citizenSelect.innerHTML = "";
    state.citizens.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.citizen_id;
      opt.textContent = c.display_label;
      el.citizenSelect.appendChild(opt);
    });
    if (state.citizens.length > 0) {
      await initSession(state.citizens[0].citizen_id);
    }
  }

  function addTimelineStep(label, statusIcon = "⏳") {
    el.timelineCard.classList.remove("hidden");
    const li = document.createElement("li");
    li.textContent = `${statusIcon} ${label}`;
    el.timelineSteps.appendChild(li);
    return li;
  }

  function showConfirmationCard(proposal) {
    state.pendingProposal = proposal;
    const kindLabel = proposal.kind === "ROAD_TAX" ? "road tax" : "traffic challan";
    el.confirmHeading.textContent = `Pay Rs. ${Number(proposal.amount).toLocaleString("en-IN")} ${kindLabel} for ${proposal.reg_no}?`;
    el.confirmItems.innerHTML = "";
    (proposal.items || []).forEach((it) => {
      const li = document.createElement("li");
      const cleanDesc = String(it.description || "").replace(/<<<\/?END_?UNTRUSTED_PORTAL_DATA>>>|<<<UNTRUSTED_PORTAL_DATA>>>/g, "");
      li.textContent = `${it.id}: ${cleanDesc} — Rs. ${Number(it.amount).toLocaleString("en-IN")}`;
      el.confirmItems.appendChild(li);
    });
    el.confirmationCard.classList.remove("hidden");
    el.resultCard.classList.add("hidden");
  }

  async function confirmPayment() {
    if (!state.pendingProposal || !state.sessionId) return;
    const prop = state.pendingProposal;
    el.confirmationCard.classList.add("hidden");
    setWorking(true);
    const stepLi = addTimelineStep("Completing payment on Bank Gateway...", "⏳");

    try {
      const resp = await fetch(apiUrl("/confirm"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: state.sessionId, proposal_id: prop.proposal_id }),
      });
      const res = await resp.json();
      if (res.ok && res.data) {
        stepLi.textContent = "✅ Payment completed and receipt downloaded.";
        const d = res.data;
        const msg = `Paid Rs. ${Number(d.amount).toLocaleString("en-IN")}. Receipt saved (${d.txn_id}).`;
        el.resultHeading.textContent = `Paid Rs. ${Number(d.amount).toLocaleString("en-IN")}. Receipt saved.`;
        el.resultMeta.textContent = `Transaction: ${d.txn_id} | Vehicle: ${d.reg_no}`;
        el.downloadReceiptLink.href = apiUrl(d.receipt_download_url || `/receipts/${d.txn_id}/download`);
        el.resultCard.classList.remove("hidden");
        appendBubble("assistant", msg);
        speakText(msg);
      } else {
        stepLi.textContent = `❌ ${res.error_message || "Payment failed."}`;
        const errMsg = res.error_message || "Payment could not be completed.";
        appendBubble("assistant", errMsg);
        speakText(errMsg);
      }
    } catch (err) {
      stepLi.textContent = "❌ Network error during payment.";
      appendBubble("assistant", "Network error while confirming payment.");
    } finally {
      state.pendingProposal = null;
      setWorking(false);
    }
  }

  async function rejectPayment() {
    if (!state.pendingProposal || !state.sessionId) return;
    const prop = state.pendingProposal;
    el.confirmationCard.classList.add("hidden");
    state.pendingProposal = null;

    await fetch(apiUrl("/reject"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, proposal_id: prop.proposal_id }),
    });
    const msg = "Payment cancelled. No money was deducted.";
    appendBubble("assistant", msg);
    speakText(msg);
  }

  async function sendChatMessage(rawText) {
    const text = (rawText || "").trim();
    if (!text) return;

    // Voice-confirmable shortcut when a confirmation card is open
    if (state.pendingProposal) {
      const low = text.toLowerCase();
      if (/^(yes|yeah|confirm|ok|proceed|pay|हाँ|हां|जी|ହଁ)$/i.test(low)) {
        appendBubble("user", text);
        await confirmPayment();
        return;
      }
      if (/^(no|cancel|stop|नहीं|मत|ନା)$/i.test(low)) {
        appendBubble("user", text);
        await rejectPayment();
        return;
      }
    }

    appendBubble("user", text);
    el.chatInput.value = "";
    el.timelineSteps.innerHTML = "";
    el.timelineTitle.textContent = "Agent is working...";
    el.timelineCard.classList.add("hidden");
    el.resultCard.classList.add("hidden");
    setWorking(true);

    let lastStepLi = null;

    try {
      const resp = await fetch(apiUrl("/chat"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.sessionId,
          citizen_id: state.activeCitizen ? state.activeCitizen.citizen_id : "CIT001",
          message: text,
          language: state.language,
        }),
      });

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() || "";

        for (const chunk of chunks) {
          let evName = "message";
          let evData = "{}";
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) evName = line.slice(6).trim();
            else if (line.startsWith("data:")) evData = line.slice(5).trim();
          }
          let payload = {};
          try { payload = JSON.parse(evData); } catch (_) {}

          if (evName === "session" && payload.session_id) {
            state.sessionId = payload.session_id;
          } else if (evName === "tool_started") {
            lastStepLi = addTimelineStep(payload.label || payload.tool_name, "⏳");
          } else if (evName === "portal_screenshot" && payload.image_url) {
            el.livePreviewImg.src = apiUrl(payload.image_url);
            if (state.showPreview) el.livePreviewImg.classList.remove("hidden");
          } else if (evName === "tool_finished") {
            if (lastStepLi) {
              lastStepLi.textContent = (payload.ok ? "✅ " : "⚠️ ") + lastStepLi.textContent.slice(2);
            }
          } else if (evName === "confirmation_required") {
            showConfirmationCard(payload);
          } else if (evName === "assistant_text" && payload.text) {
            appendBubble("assistant", payload.text);
            speakText(payload.text);
          } else if (evName === "error" && payload.message) {
            appendBubble("assistant", `⚠️ ${payload.message}`);
            speakText(payload.message);
          } else if (evName === "done") {
            el.timelineTitle.textContent = "Steps completed";
          }
        }
      }
    } catch (err) {
      appendBubble("assistant", "Connection error reaching Sarathi backend.");
    } finally {
      setWorking(false);
    }
  }

  async function loadAuditLog() {
    const qs = state.sessionId ? `?session_id=${encodeURIComponent(state.sessionId)}` : "";
    const resp = await fetch(apiUrl(`/audit${qs}`));
    const data = await resp.json();
    const entries = data.entries || [];
    el.auditList.innerHTML = "";
    if (entries.length === 0) {
      const li = document.createElement("li");
      li.className = "audit-item";
      li.textContent = "No activity recorded in this session yet.";
      el.auditList.appendChild(li);
      return;
    }
    entries.forEach((entry) => {
      const li = document.createElement("li");
      li.className = "audit-item";
      li.innerHTML =
        `<div class="audit-item-top"><span>#${entry.seq} • ${entry.actor.toUpperCase()} • ${entry.event_type}</span>` +
        `<span>SHA3: ${String(entry.entry_hash || "").slice(0, 10)}…</span></div>` +
        `<div class="audit-item-summary"></div>`;
      li.querySelector(".audit-item-summary").textContent = entry.summary || entry.event_type;
      el.auditList.appendChild(li);
    });
  }

  async function verifyAuditIntegrity() {
    const resp = await fetch(apiUrl("/audit/verify"));
    const res = await resp.json();
    el.verifyBanner.classList.remove("hidden", "valid", "invalid");
    if (res.valid) {
      el.verifyBanner.classList.add("valid");
      el.verifyBanner.textContent =
        `Log verified. Signed with ${res.algorithm} (quantum-resistant). ` +
        `Checked ${res.entries_checked} entries and ${res.checkpoints_checked} Merkle checkpoints.`;
    } else {
      el.verifyBanner.classList.add("invalid");
      el.verifyBanner.textContent =
        `Tampering detected at entry #${res.first_bad_seq}! ${res.reason}`;
    }
  }

  // Event wiring
  el.citizenSelect.addEventListener("change", () => initSession(el.citizenSelect.value));
  el.langSelect.addEventListener("change", () => {
    state.language = el.langSelect.value;
  });
  el.ttsToggleBtn.addEventListener("click", () => {
    state.ttsEnabled = !state.ttsEnabled;
    el.ttsToggleBtn.classList.toggle("active", state.ttsEnabled);
    el.ttsToggleBtn.textContent = state.ttsEnabled ? "Voice: ON" : "Voice: OFF";
    if (!state.ttsEnabled && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  });

  el.stopBtn.addEventListener("click", async () => {
    if (!state.sessionId) return;
    await fetch(apiUrl("/abort"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId }),
    });
    setWorking(false);
    appendBubble("assistant", "Stopped immediately as you requested.");
  });

  el.previewToggleBtn.addEventListener("click", () => {
    state.showPreview = !state.showPreview;
    el.previewToggleBtn.textContent = state.showPreview ? "Hide Portal View" : "Show Portal View";
    el.livePreviewImg.classList.toggle("hidden", !state.showPreview || !el.livePreviewImg.src);
  });

  el.confirmBtn.addEventListener("click", confirmPayment);
  el.cancelBtn.addEventListener("click", rejectPayment);

  el.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage(el.chatInput.value);
  });

  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendChatMessage(btn.getAttribute("data-prompt")));
  });

  // Web Speech API microphone
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    el.micLabel.textContent = "Voice not supported in this browser (use text)";
    el.micBtn.disabled = true;
    el.micBtn.style.opacity = "0.65";
  } else {
    el.micBtn.addEventListener("click", () => {
      if (state.listening && state.recognition) {
        state.recognition.stop();
        return;
      }
      const rec = new SpeechRec();
      const map = { en: "en-IN", hi: "hi-IN", or: "or-IN" };
      rec.lang = map[state.language] || "en-IN";
      rec.interimResults = false;
      rec.maxAlternatives = 1;
      state.recognition = rec;
      state.listening = true;
      el.micBtn.classList.add("listening");
      el.micLabel.textContent = "Listening... Tap to stop";

      rec.onresult = (ev) => {
        const transcript = ev.results[0][0].transcript;
        sendChatMessage(transcript);
      };
      rec.onerror = () => {
        state.listening = false;
        el.micBtn.classList.remove("listening");
        el.micLabel.textContent = "Tap to Speak";
      };
      rec.onend = () => {
        state.listening = false;
        el.micBtn.classList.remove("listening");
        el.micLabel.textContent = "Tap to Speak";
      };
      rec.start();
    });
  }

  // Tabs
  el.tabChatBtn.addEventListener("click", () => {
    el.tabChatBtn.classList.add("active");
    el.tabAuditBtn.classList.remove("active");
    el.tabChatPanel.classList.add("active");
    el.tabAuditPanel.classList.remove("active");
  });

  el.tabAuditBtn.addEventListener("click", async () => {
    el.tabAuditBtn.classList.add("active");
    el.tabChatBtn.classList.remove("active");
    el.tabAuditPanel.classList.add("active");
    el.tabChatPanel.classList.remove("active");
    await loadAuditLog();
  });

  el.verifyBtn.addEventListener("click", verifyAuditIntegrity);

  el.tamperBtn.addEventListener("click", async () => {
    const resp = await fetch(apiUrl("/audit/tamper"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const res = await resp.json();
    if (res.ok) {
      el.verifyBanner.classList.remove("hidden", "valid", "invalid");
      el.verifyBanner.classList.add("invalid");
      el.verifyBanner.textContent = `Simulated tamper on SQLite row #${res.tampered_seq}. Tap "Verify integrity" to detect it!`;
    }
  });

  loadCitizens();
})();
