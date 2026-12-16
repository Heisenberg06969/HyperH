(() => {
  // =========================================================================
  // 1. 60 FPS Live Capsule Pill Canvas
  // =========================================================================
  const heroCanvas = document.getElementById("heroPillCanvas");
  const hctx = heroCanvas.getContext("2d");
  const pillCaption = document.getElementById("pillCaption");
  const stateButtons = Array.from(document.querySelectorAll(".state-btn"));
  const autoCycleBtn = document.getElementById("autoCycleBtn");

  const PILL_STATES = {
    orange: {
      accent: "#FE6807",
      bg: "rgba(9, 8, 13, 0.97)",
      border: "rgba(254, 104, 7, 0.53)",
      glow: "rgba(254, 104, 7, 0.15)",
      caption: "Hold Right Alt — listens while you speak",
    },
    locked: {
      accent: "#FF9248",
      bg: "rgba(9, 8, 13, 0.97)",
      border: "rgba(255, 146, 72, 0.55)",
      glow: "rgba(255, 146, 72, 0.16)",
      caption: "Double-tap Right Alt — keeps listening hands-free",
    },
    amber: {
      accent: "#FDBA74",
      bg: "rgba(9, 8, 13, 0.97)",
      border: "rgba(254, 104, 7, 0.43)",
      glow: "rgba(254, 104, 7, 0.12)",
      caption: "Tidying your words and fixing mistakes...",
    },
    green: {
      accent: "#22C55E",
      bg: "rgba(9, 8, 13, 0.97)",
      border: "rgba(34, 197, 94, 0.47)",
      glow: "rgba(34, 197, 94, 0.13)",
      caption: "Done — typed cleanly right where you were pointing",
    },
    rewrite: {
      accent: "#F2F0EC",
      bg: "rgba(26, 26, 30, 0.97)",
      border: "rgba(242, 240, 236, 0.49)",
      glow: "rgba(242, 240, 236, 0.12)",
      caption: "Highlight + Ctrl+Alt+H — edit or translate selected text",
    },
  };

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let activePillState = "orange";
  let autoCycle = !prefersReducedMotion;
  const cycleOrder = ["orange", "locked", "amber", "green", "rewrite"];
  let lastAutoStep = performance.now();
  let phase = 0;
  let lastFrameMs = performance.now();
  let canvasCssW = 280;
  let canvasCssH = 92;
  let isCanvasVisible = true;
  let rafId = null;

  if (prefersReducedMotion) {
    autoCycleBtn.setAttribute("aria-pressed", "false");
    autoCycleBtn.textContent = "Auto Play: Off";
  }

  function updateCanvasMetrics() {
    const rect = heroCanvas.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      canvasCssW = rect.width;
      canvasCssH = rect.height;
    }
  }
  updateCanvasMetrics();

  if ("ResizeObserver" in window) {
    const ro = new ResizeObserver(updateCanvasMetrics);
    ro.observe(heroCanvas);
  } else {
    window.addEventListener("resize", updateCanvasMetrics);
  }

  function setPillState(stateKey, fromUser = false) {
    if (!PILL_STATES[stateKey]) return;
    activePillState = stateKey;
    if (fromUser) {
      autoCycle = false;
      autoCycleBtn.setAttribute("aria-pressed", "false");
      autoCycleBtn.textContent = "Auto Play: Off";
    }
    stateButtons.forEach((btn) => {
      btn.setAttribute("aria-pressed", String(btn.dataset.pillState === stateKey));
    });
    pillCaption.textContent = PILL_STATES[stateKey].caption;
  }

  stateButtons.forEach((btn) => {
    btn.addEventListener("click", () => setPillState(btn.dataset.pillState, true));
  });

  autoCycleBtn.addEventListener("click", () => {
    autoCycle = !autoCycle;
    autoCycleBtn.setAttribute("aria-pressed", String(autoCycle));
    autoCycleBtn.textContent = `Auto Play: ${autoCycle ? "On" : "Off"}`;
    lastAutoStep = performance.now();
  });

  function roundRect(c, x, y, w, h, r) {
    const rad = Math.min(r, w / 2, h / 2);
    c.beginPath();
    c.moveTo(x + rad, y);
    c.arcTo(x + w, y, x + w, y + h, rad);
    c.arcTo(x + w, y + h, x, y + h, rad);
    c.arcTo(x, y + h, x, y, rad);
    c.arcTo(x, y, x + w, y, rad);
    c.closePath();
  }

  function drawHeroPill(nowMs) {
    const dtFrames = Math.min((nowMs - lastFrameMs) / 16.0, 3.0);
    lastFrameMs = nowMs;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cw = Math.max(260, Math.round(canvasCssW * dpr));
    const ch = Math.max(84, Math.round(canvasCssH * dpr));
    if (heroCanvas.width !== cw || heroCanvas.height !== ch) {
      heroCanvas.width = cw;
      heroCanvas.height = ch;
    }

    if (autoCycle && nowMs - lastAutoStep > 2400) {
      lastAutoStep = nowMs;
      const idx = cycleOrder.indexOf(activePillState);
      const next = cycleOrder[(idx + 1) % cycleOrder.length];
      setPillState(next, false);
    }

    const st = PILL_STATES[activePillState];
    const w = cw / dpr;
    const h = ch / dpr;

    // Exact 152x52 geometry from src/ui_pill.py scaled cleanly to canvas
    const pillW = 152;
    const pillH = 52;
    const s = Math.min((w - 12) / pillW, (h - 12) / pillH);
    const ox = (w - pillW * s) / 2;
    const oy = (h - pillH * s) / 2;

    hctx.save();
    hctx.scale(dpr, dpr);
    hctx.clearRect(0, 0, w, h);
    hctx.translate(ox, oy);
    hctx.scale(s, s);

    // Subtle outer ambient ring (pad - 2 = 1px)
    roundRect(hctx, 1, 1, pillW - 2, pillH - 2, (pillH - 2) / 2);
    hctx.fillStyle = st.glow;
    hctx.fill();

    // Main dark capsule with crisp 1px border (pad = 3px)
    roundRect(hctx, 3, 3, pillW - 6, pillH - 6, (pillH - 6) / 2);
    hctx.fillStyle = st.bg;
    hctx.fill();
    hctx.lineWidth = 1;
    hctx.strokeStyle = st.border;
    hctx.stroke();

    // Left circular emblem (34x34 at x0=9, y0=9, center 26,26)
    hctx.beginPath();
    hctx.arc(26, 26, 17, 0, Math.PI * 2);
    hctx.fillStyle = st.accent;
    hctx.fill();

    // Mini 5-part waveform silhouette inside emblem (dot + 4 rounded bars)
    hctx.fillStyle = "#09080D";
    hctx.beginPath();
    hctx.arc(16.5, 25.5, 1.5, 0, Math.PI * 2);
    hctx.fill();
    const emblemBars = [
      [20.5, 21.0, 30.0],
      [25.0, 16.0, 35.0],
      [29.5, 20.0, 31.0],
      [34.0, 23.0, 28.0],
    ];
    for (const [bx, top, bot] of emblemBars) {
      roundRect(hctx, bx - 1, top, 2, bot - top, 1);
      hctx.fill();
    }

    // Crisp centered padlock badge on top-right edge of emblem when hands-free locked
    if (activePillState === "locked") {
      hctx.beginPath();
      hctx.arc(40, 13, 6, 0, Math.PI * 2);
      hctx.fillStyle = "#09080D";
      hctx.fill();
      hctx.lineWidth = 1;
      hctx.strokeStyle = st.accent;
      hctx.stroke();

      hctx.beginPath();
      hctx.moveTo(38.2, 12.8);
      hctx.lineTo(38.2, 11.5);
      hctx.arc(40, 11.5, 1.8, Math.PI, Math.PI * 2);
      hctx.lineTo(41.8, 12.8);
      hctx.strokeStyle = st.accent;
      hctx.lineWidth = 1.2;
      hctx.lineCap = "round";
      hctx.stroke();

      hctx.fillStyle = st.accent;
      roundRect(hctx, 37.4, 12.5, 5.2, 4, 1);
      hctx.fill();

      hctx.beginPath();
      hctx.arc(40, 14.5, 0.75, 0, Math.PI * 2);
      hctx.fillStyle = "#09080D";
      hctx.fill();
    }

    // Center-right indicator matching _render_frame & _tick_animation
    if (activePillState === "green") {
      hctx.beginPath();
      hctx.moveTo(96 - 11, 26 + 1);
      hctx.lineTo(96 - 3, 26 + 9);
      hctx.lineTo(96 + 12, 26 - 8);
      hctx.strokeStyle = st.accent;
      hctx.lineWidth = 4;
      hctx.lineCap = "round";
      hctx.lineJoin = "round";
      hctx.stroke();
    } else {
      const baseHeights = [9.0, 18.0, 26.0, 15.0, 22.0, 11.0, 17.0];
      const isThinking = activePillState === "amber";
      phase += (isThinking ? 0.16 : 0.13) * dtFrames;

      // Simulated speech envelope oscillation when live previewing talking/locked/rewrite
      const speechEnv = 0.55 + 0.35 * Math.sin(phase * 0.42);
      hctx.fillStyle = st.accent;

      for (let i = 0; i < baseHeights.length; i++) {
        const baseH = baseHeights[i];
        let bh;
        if (isThinking) {
          const pulse = 0.3 + 0.7 * (0.5 + 0.5 * Math.sin(phase - i * 0.75));
          bh = Math.max(4.5, Math.min(24.0, baseH * 0.82 * pulse));
        } else {
          const wave = 0.5 + 0.5 * Math.sin(phase - i * 0.65);
          bh = Math.max(4.5, Math.min(28.0, baseH * (0.28 + 0.72 * wave) * (0.48 + 0.85 * speechEnv)));
        }
        const x0 = 59 + i * 11;
        const barW = 5;
        roundRect(hctx, x0, 26 - bh / 2, barW, bh, barW / 2);
        hctx.fill();
      }
    }

    hctx.restore();
    if (isCanvasVisible && !document.hidden) {
      rafId = requestAnimationFrame(drawHeroPill);
    } else {
      rafId = null;
    }
  }

  function startCanvasLoop() {
    if (rafId === null && isCanvasVisible && !document.hidden) {
      lastFrameMs = performance.now();
      rafId = requestAnimationFrame(drawHeroPill);
    }
  }

  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver(
      (entries) => {
        isCanvasVisible = entries[0]?.isIntersecting ?? true;
        if (isCanvasVisible) startCanvasLoop();
      },
      { threshold: 0.05 }
    );
    io.observe(heroCanvas);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) startCanvasLoop();
  });

  startCanvasLoop();

  // Close mobile nav drawer on link click, Escape, or outside click
  const mobileMenu = document.getElementById("mobileMenu");
  if (mobileMenu) {
    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        mobileMenu.open = false;
      });
    });
    document.addEventListener("click", (e) => {
      if (mobileMenu.open && !mobileMenu.contains(e.target)) {
        mobileMenu.open = false;
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && mobileMenu.open) {
        mobileMenu.open = false;
      }
    });
  }

  // =========================================================================
  // 2. Interactive Preview Tabs
  // =========================================================================
  const labTabs = Array.from(document.querySelectorAll(".lab-tab"));
  const labPanels = Array.from(document.querySelectorAll(".lab-panel"));

  labTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const targetId = tab.getAttribute("aria-controls");
      labTabs.forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
      labPanels.forEach((p) => {
        p.hidden = p.id !== targetId;
      });
    });
  });

  // =========================================================================
  // 3. Tab 1: Fixes Mistakes Preview
  // =========================================================================
  const PRESETS = [
    {
      id: "backtrack",
      label: "Changed My Mind",
      mode: "default",
      raw: "Let's schedule the call for 2 pm, sorry uh actually 4 30 pm, total budget is five hundred rupees and 95 percent confirmed.",
    },
    {
      id: "code",
      label: "File Names & Acronyms",
      mode: "code",
      raw: "Open pipeline dot py and check why hyper h gave a quick error from groq api.",
    },
    {
      id: "short",
      label: "Short Quick Reply",
      mode: "chat",
      raw: "sounds good see you soon",
    },
    {
      id: "list",
      label: "Grocery List",
      mode: "default",
      raw: "Groceries for tonight new line one eggs two milk three sourdough bread",
    },
  ];

  const rawSpeechInput = document.getElementById("rawSpeechInput");
  const cleanOutput = document.getElementById("cleanOutput");
  const appModeSelect = document.getElementById("appModeSelect");
  const runDictationBtn = document.getElementById("runDictationBtn");
  const presetBar = document.getElementById("presetBar");
  const dictPathBadge = document.getElementById("dictPathBadge");
  const dictTelemetry = document.getElementById("dictTelemetry");

  function transformDictation(raw, mode) {
    let text = raw.trim();
    if (!text) {
      return { output: "", fast: false, path: "Waiting", notes: "Pick an example above." };
    }

    const words = text.split(/\s+/);
    const hasSpecial = /\b(sorry|actually|wait|mean|new line|next line|one|two|ask hyper|hey hyper|percent|rupees|dot py)\b/i.test(text);
    const endsQuestion = /^(who|what|where|when|why|how|can|is|are|do|does|did)\b/i.test(text);

    if (words.length < 7 && !hasSpecial && (mode === "default" || mode === "chat")) {
      const cap = text.charAt(0).toUpperCase() + text.slice(1) + (endsQuestion && !/[?.!]$/.test(text) ? "?" : ".");
      return {
        output: cap,
        fast: true,
        path: "Instant Typed",
        notes: "Short everyday replies skip extra AI steps so they type even faster.",
      };
    }

    text = text.replace(/\bhyper h\b/gi, "HyperH");
    text = text.replace(/\bgroq\b/gi, "Groq");
    text = text.replace(/\b(\w+)\s+dot\s+(py|ts|js|json|md)\b/gi, "$1.$2");
    text = text.replace(/\bapi\b/gi, "API");

    text = text.replace(/\b2\s*pm,?\s*(?:sorry|actually|uh)+(?:\s+(?:sorry|actually|uh))*\s*4\s+30\s*pm\b/gi, "4:30 PM");
    text = text.replace(/([^,.!?]+),\s*(?:sorry|actually|wait no|i mean)(?:\s+(?:uh|actually|make it))*\s+([^,.!?]+)/gi, "$2");

    text = text.replace(/\bfive hundred rupees\b/gi, "₹500");
    text = text.replace(/\b(\d+)\s+rupees\b/gi, "₹$1");
    text = text.replace(/\b(\d+)\s+percent\b/gi, "$1%");
    text = text.replace(/\b(\d{1,2})\s+(\d{2})\s*(am|pm)\b/gi, (_, h, m, ap) => `${h}:${m} ${ap.toUpperCase()}`);

    text = text.replace(/\s*\b(new line|next line)\b\s*/gi, "\n");
    text = text.replace(/\s*\b(new paragraph|next paragraph)\b\s*/gi, "\n\n");

    text = text.replace(/\bone\s+([^,.\n]+?)\s+two\s+([^,.\n]+?)\s+three\s+([^.\n]+)/i, (_, a, b, c) => {
      const cap = (s) => s.trim().charAt(0).toUpperCase() + s.trim().slice(1);
      return `1. ${cap(a)}\n2. ${cap(b)}\n3. ${cap(c)}`;
    });

    text = text.replace(/\b(uh+|um+)\b\s*/gi, "");
    text = text.replace(/\s+,/g, ",").replace(/\s+\./g, ".").replace(/ {2,}/g, " ").trim();
    text = text.charAt(0).toUpperCase() + text.slice(1);
    if (!/[.!?]$/.test(text) && !text.includes("\n1.")) {
      text += endsQuestion ? "?" : ".";
    }

    if (mode === "email") {
      return {
        output: `Hi,\n\n${text}\n\nBest,`,
        fast: false,
        path: "Work Email Style",
        notes: "Formatted with email greeting and sign-off, plus clean numbers and times.",
      };
    }

    if (mode === "chat") {
      const casual = text.replace(/\.$/, "");
      return {
        output: casual,
        fast: false,
        path: "Quick Chat Style",
        notes: "Tight casual chat format without heavy punctuation.",
      };
    }

    if (mode === "code") {
      const noDot = text.replace(/\.$/, "");
      const hasFiles = /\.(py|ts|js|json|md)\b|\bAPI\b/.test(noDot);
      return {
        output: noDot,
        fast: false,
        path: "Tech Notes Style",
        notes: hasFiles
          ? "Preserves exact file extensions and acronyms while cleaning spoken filler."
          : "Concise note phrasing without trailing period.",
      };
    }

    return {
      output: text,
      fast: false,
      path: "Cleaned & Formatted",
      notes: "Removed hesitation, updated your correction, and formatted numbers and times.",
    };
  }

  let replayTimer = null;
  function renderDictation(animateReplay = false) {
    if (replayTimer) clearTimeout(replayTimer);
    const res = transformDictation(rawSpeechInput.textContent, appModeSelect.value);
    if (animateReplay) {
      dictPathBadge.textContent = "Tidying...";
      dictPathBadge.className = "status-tag";
      cleanOutput.style.opacity = "0.45";
      replayTimer = setTimeout(() => {
        cleanOutput.textContent = res.output;
        cleanOutput.style.opacity = "1";
        dictPathBadge.textContent = res.path;
        dictPathBadge.className = res.fast ? "status-tag ok" : "status-tag";
      }, 220);
    } else {
      cleanOutput.textContent = res.output;
      cleanOutput.style.opacity = "1";
      dictPathBadge.textContent = res.path;
      dictPathBadge.className = res.fast ? "status-tag ok" : "status-tag";
    }
    dictTelemetry.innerHTML = res.fast
      ? `<span class="ok"><strong>Fast Path:</strong> ${res.notes}</span>`
      : `<span class="accent"><strong>What changed:</strong></span> <span>${res.notes}</span>`;
  }

  PRESETS.forEach((p, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chip${idx === 0 ? " active" : ""}`;
    btn.textContent = p.label;
    btn.addEventListener("click", () => {
      presetBar.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      rawSpeechInput.textContent = p.raw;
      appModeSelect.value = p.mode;
      renderDictation(false);
    });
    presetBar.appendChild(btn);
  });

  runDictationBtn.addEventListener("click", () => renderDictation(true));
  appModeSelect.addEventListener("change", () => renderDictation(false));
  renderDictation(false);

  const copyStartBtn = document.getElementById("copyStartBtn");
  if (copyStartBtn) {
    copyStartBtn.addEventListener("click", async () => {
      const snippet = [
        "git clone https://github.com/Heisenberg06969/HyperH.git",
        "cd HyperH",
        "pip install -r requirements.txt",
        "python run.py",
      ].join("\n");
      try {
        await navigator.clipboard.writeText(snippet);
        copyStartBtn.textContent = "Copied!";
        setTimeout(() => { copyStartBtn.textContent = "Copy Commands"; }, 1800);
      } catch {
        copyStartBtn.textContent = "Select & Copy Above";
      }
    });
  }

  const copyUsdtBtn = document.getElementById("copyUsdtBtn");
  if (copyUsdtBtn) {
    copyUsdtBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText("TPxdc8AbiRe5KrPxNexdtL1knp2NYWZy3d");
        copyUsdtBtn.textContent = "Copied USDT!";
        setTimeout(() => { copyUsdtBtn.textContent = "Copy USDT (TRC20)"; }, 1800);
      } catch {
        copyUsdtBtn.textContent = "Copy Address";
      }
    });
  }

  // =========================================================================
  // 4. Tab 2: Ask AI & Rewrite Preview
  // =========================================================================
  const ASK_SCENARIOS = [
    {
      id: "inline",
      chip: "Ask Mid-Sentence",
      title: "ASK AI WHILE TALKING",
      input: "I'm booking the conference flight to ask Hyper what is the capital of Japan end next Tuesday.",
      instruction: "Detects your question right inside the sentence and fills in the answer cleanly.",
      output: "I'm booking the conference flight to Tokyo next Tuesday.",
      meta: "No switching browser tabs—just keep talking and the answer lands right inside your sentence.",
    },
    {
      id: "timer",
      chip: "Save a Reminder",
      title: "WRITE NOW, REMIND ME LATER",
      input: "Hey Rahul, export the 60fps cut by tonight. Hey Hyper, remind me to send this in 15 minutes.",
      instruction: "Separates your message from the reminder automatically so nothing extra gets typed.",
      output: "Hey Rahul, export the 60fps cut by tonight.\n\n[Reminder set for 15 minutes · Remembers this was for Slack]",
      meta: "A popup appears later with a Copy Message button and tells you which app the message is for.",
    },
    {
      id: "rewrite_slack",
      chip: "Make It Shorter",
      title: "HIGHLIGHT & REWRITE IN PLACE",
      input: "Hey I just wanted to politely follow up and ask if maybe you happen to have any update on when today's video will be ready?",
      instruction: "Hold Ctrl+Alt+H and say: \"Make this crisp for Slack\"",
      output: "Any update on today's video ETA?",
      meta: "Replaces only the text you highlighted without touching anything else on your screen.",
    },
    {
      id: "rewrite_es",
      chip: "Translate to Spanish",
      title: "HIGHLIGHT & TRANSLATE",
      input: "Voice typing on Windows should feel instant and stay simple.",
      instruction: "Hold Ctrl+Alt+H and say: \"Translate to Spanish\"",
      output: "El dictado por voz en Windows debe sentirse instantáneo y sencillo.",
      meta: "Works inside any chat box, email draft, or document.",
    },
  ];

  const askChipBar = document.getElementById("askChipBar");
  const askInputTitle = document.getElementById("askInputTitle");
  const askInputBox = document.getElementById("askInputBox");
  const askInstructionBox = document.getElementById("askInstructionBox");
  const askOutputBox = document.getElementById("askOutputBox");
  const askTelemetry = document.getElementById("askTelemetry");

  function renderAskScenario(sc) {
    askInputTitle.textContent = sc.title;
    askInputBox.textContent = sc.input;
    askInstructionBox.textContent = sc.instruction;
    askOutputBox.textContent = sc.output;
    askTelemetry.innerHTML = `<span class="accent"><strong>Why it helps:</strong></span> <span>${sc.meta}</span>`;
  }

  ASK_SCENARIOS.forEach((sc, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chip${idx === 0 ? " active" : ""}`;
    btn.textContent = sc.chip;
    btn.addEventListener("click", () => {
      askChipBar.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      renderAskScenario(sc);
    });
    askChipBar.appendChild(btn);
  });
  renderAskScenario(ASK_SCENARIOS[0]);

  // =========================================================================
  // 5. Tab 3: Online or Offline Mode Preview
  // =========================================================================
  const engineCards = Array.from(document.querySelectorAll(".engine-card"));
  const sttQuotaLabel = document.getElementById("sttQuotaLabel");
  const sttQuotaFill = document.getElementById("sttQuotaFill");
  const llmQuotaLabel = document.getElementById("llmQuotaLabel");
  const llmQuotaFill = document.getElementById("llmQuotaFill");
  const chainPills = document.getElementById("chainPills");
  const engineSummary = document.getElementById("engineSummary");
  const sim429Btn = document.getElementById("sim429Btn");
  const resetQuotaBtn = document.getElementById("resetQuotaBtn");

  let simEngine = "cloud";
  let failoverStep = 0;

  const BACKUP_CHAIN = ["Primary Helper", "Backup Helper 1", "Backup Helper 2"];

  function updateEngineBoard() {
    engineCards.forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.engine === simEngine)));

    if (simEngine === "cloud") {
      sttQuotaLabel.textContent = "Online fast voice · Ready";
      sttQuotaFill.style.width = "20%";
      sttQuotaFill.className = "quota-fill";

      llmQuotaLabel.textContent =
        failoverStep === 0
          ? `${BACKUP_CHAIN[0]} · Active`
          : `${BACKUP_CHAIN[failoverStep]} · Switched seamlessly`;
      llmQuotaFill.style.width = failoverStep === 0 ? "45%" : "18%";
      llmQuotaFill.className = failoverStep > 0 ? "quota-fill warn" : "quota-fill";

      engineSummary.textContent =
        "If one online helper gets busy for the day, HyperH switches quietly to a backup so you never get stuck mid-sentence.";
      sim429Btn.disabled = false;
    } else if (simEngine === "hybrid") {
      sttQuotaLabel.textContent = "Voice processed on your PC · Unlimited";
      sttQuotaFill.style.width = "100%";
      sttQuotaFill.className = "quota-fill local";

      llmQuotaLabel.textContent = `${BACKUP_CHAIN[failoverStep]} · Grammar & AI online`;
      llmQuotaFill.style.width = "28%";
      llmQuotaFill.className = "quota-fill";

      engineSummary.textContent =
        "Your recorded voice never leaves your computer; only plain text is polished online.";
      sim429Btn.disabled = false;
    } else {
      sttQuotaLabel.textContent = "Runs right on your PC · Unlimited";
      sttQuotaFill.style.width = "100%";
      sttQuotaFill.className = "quota-fill local";

      llmQuotaLabel.textContent = "Offline cleanup rules · No internet needed";
      llmQuotaFill.style.width = "100%";
      llmQuotaFill.className = "quota-fill local";

      engineSummary.textContent =
        "Works completely offline on flights or without Wi-Fi. Great for privacy and unlimited everyday use.";
      sim429Btn.disabled = true;
    }

    chainPills.innerHTML = "";
    if (simEngine === "offline") {
      const span = document.createElement("span");
      span.className = "chain-node active";
      span.textContent = "100% On-Device";
      chainPills.appendChild(span);
    } else {
      BACKUP_CHAIN.forEach((m, idx) => {
        const span = document.createElement("span");
        span.className = "chain-node";
        span.textContent = m;
        if (idx < failoverStep) span.classList.add("exhausted");
        else if (idx === failoverStep) span.classList.add("active");
        chainPills.appendChild(span);
      });
    }
  }

  engineCards.forEach((card) => {
    card.addEventListener("click", () => {
      simEngine = card.dataset.engine;
      updateEngineBoard();
    });
  });

  sim429Btn.addEventListener("click", () => {
    failoverStep = (failoverStep + 1) % BACKUP_CHAIN.length;
    updateEngineBoard();
  });

  resetQuotaBtn.addEventListener("click", () => {
    failoverStep = 0;
    updateEngineBoard();
  });

  updateEngineBoard();
})();
