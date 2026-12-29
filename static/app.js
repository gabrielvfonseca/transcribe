(() => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("fileInput");
  const fileCard = document.getElementById("fileCard");
  const fileName = document.getElementById("fileName");
  const fileSize = document.getElementById("fileSize");
  const removeFileBtn = document.getElementById("removeFileBtn");
  const startBtn = document.getElementById("startBtn");
  const actionNote = document.getElementById("actionNote");
  const dropHint = document.getElementById("dropHint");

  // Fixed settings: Portuguese (Portugal), standard.
  const FIXED_LANGUAGE = "pt";
  const FIXED_MODEL = "small";
  const FIXED_VAD = true;
  const FIXED_BEAM = 5;

  const progressSection = document.getElementById("progressSection");
  const progressTitle = document.getElementById("progressTitle");
  const progressMessage = document.getElementById("progressMessage");
  const progressFill = document.getElementById("progressFill");
  const progressDetail = document.getElementById("progressDetail");
  const progressModel = document.getElementById("progressModel");
  const percentBadge = document.getElementById("percentBadge");

  const resultSection = document.getElementById("resultSection");
  const resultSummary = document.getElementById("resultSummary");
  const downloadJsx = document.getElementById("downloadJsx");
  const downloadSrt = document.getElementById("downloadSrt");
  const downloadTxt = document.getElementById("downloadTxt");
  const downloadVtt = document.getElementById("downloadVtt");
  const previewBox = document.getElementById("previewBox");
  const newJobBtn = document.getElementById("newJobBtn");

  const errorSection = document.getElementById("errorSection");
  const errorMessage = document.getElementById("errorMessage");
  const retryBtn = document.getElementById("retryBtn");

  const healthPill = document.getElementById("healthPill");
  const healthText = document.getElementById("healthText");

  let selectedFile = null;
  let currentJobId = null;
  let eventSource = null;
  let previewData = { srt: "", txt: "" };

  function formatBytes(bytes) {
    if (!bytes && bytes !== 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let i = 0;
    let n = bytes;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i++;
    }
    return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function show(el) {
    el.classList.remove("hidden");
  }
  function hide(el) {
    el.classList.add("hidden");
  }

  function setHealth(ok, message) {
    healthPill.classList.toggle("ok", !!ok);
    healthPill.classList.toggle("bad", ok === false);
    healthText.textContent = message;
  }

  async function checkHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();
      if (data.ok) {
        setHealth(true, "Tudo pronto para começar");
      } else {
        const parts = [];
        if (data.ffmpeg && !data.ffmpeg.ok) parts.push("FFmpeg não encontrado");
        if (data.faster_whisper && !data.faster_whisper.ok)
          parts.push("faster-whisper não instalado");
        setHealth(false, parts.join(" • ") || "Há um problema no sistema");
      }
    } catch (e) {
      setHealth(false, "Não consegui conectar ao servidor local");
    }
  }

  function setFile(file) {
    selectedFile = file || null;
    if (selectedFile) {
      fileName.textContent = selectedFile.name;
      fileSize.textContent = formatBytes(selectedFile.size);
      show(fileCard);
      dropHint.textContent = "Ficheiro selecionado. Pode trocar se quiser.";
      startBtn.disabled = false;
      actionNote.textContent = 'Tudo pronto. Clique em "Criar legendas".';
    } else {
      fileInput.value = "";
      hide(fileCard);
      dropHint.textContent = "Nenhum ficheiro selecionado";
      startBtn.disabled = true;
      actionNote.textContent = "Selecione um vídeo para começar.";
    }
  }

  function resetUIForNewJob() {
    hide(progressSection);
    hide(resultSection);
    hide(errorSection);
    setProgress(0, "Preparando...", "Aguarde um momento.", "Iniciando");
    previewBox.textContent = "Carregando prévia...";
    previewData = { srt: "", txt: "" };
    currentJobId = null;
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  }

  function setProgress(percent, title, message, detail) {
    const safe = Math.max(0, Math.min(100, Number(percent) || 0));
    progressFill.style.width = safe + "%";
    percentBadge.textContent = safe + "%";
    if (title) progressTitle.textContent = title;
    if (message) progressMessage.textContent = message;
    if (detail) progressDetail.textContent = detail;
    // Indeterminate when running but no real percent yet
    if (safe === 0 && title && title !== "Pronto!") {
      progressFill.classList.add("indeterminate");
    } else {
      progressFill.classList.remove("indeterminate");
    }
  }

  function stageTitle(stage) {
    const map = {
      queued: "Na fila...",
      extracting: "Preparando o áudio...",
      loading_model: "Carregando o modelo...",
      transcribing: "Transcrevendo o áudio...",
      retry: "Tentando de novo...",
      done: "Pronto!",
      error: "Erro",
    };
    return map[stage] || "Trabalhando...";
  }

  function describeModel(value) {
    const map = {
      base: "Modelo: mais rápido",
      small: "Modelo: rápido e bom",
      medium: "Modelo: mais preciso",
      "large-v3-turbo": "Modelo: muito preciso",
    };
    return map[value] || `Modelo: ${value}`;
  }

  function showError(message) {
    hide(progressSection);
    show(errorSection);
    errorMessage.textContent = message || "Ocorreu um erro desconhecido.";
    startBtn.disabled = !selectedFile;
  }

  async function loadPreview(jobId) {
    try {
      const res = await fetch(`/api/jobs/${jobId}/preview`);
      if (!res.ok) throw new Error("preview");
      const data = await res.json();
      previewData = {
        srt: data.srt || "(Sem prévia disponível)",
        txt: data.txt || "(Sem prévia disponível)",
      };
      renderPreview();
    } catch (e) {
      previewBox.textContent =
        "Não foi possível carregar a prévia (mas os ficheiros podem ser descarregados).";
    }
  }

  function renderPreview() {
    const active = document.querySelector(".tab.active");
    const tab = active ? active.dataset.tab : "srt";
    previewBox.textContent = previewData[tab] || "(Vazio)";
  }

  function showResult(job) {
    hide(progressSection);
    hide(errorSection);
    show(resultSection);

    const count = job.result?.segments_count ?? 0;
    const duration = job.result?.duration;
    const lang = job.result?.language || "pt";
    const parts = [];
    parts.push(`${count} trecho${count === 1 ? "" : "s"} de legenda`);
    if (duration) {
      const mins = Math.floor(duration / 60);
      const secs = Math.round(duration % 60);
      parts.push(`duração do áudio: ${mins}m ${secs}s`);
    }
    parts.push(`idioma: ${lang}`);
    resultSummary.textContent = parts.join(" • ");

    const base = `/api/jobs/${job.id}/download`;
    downloadJsx.href = `${base}/jsx`;
    downloadSrt.href = `${base}/srt`;
    downloadTxt.href = `${base}/txt`;
    downloadVtt.href = `${base}/vtt`;

    loadPreview(job.id);
    resultSection.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function handleJobUpdate(job) {
    if (!job) return;
    currentJobId = job.id;

    if (job.status === "queued" || job.status === "running") {
      show(progressSection);
      hide(errorSection);
      hide(resultSection);
      const pct = typeof job.percent === "number" ? job.percent : 0;
      setProgress(
        pct,
        stageTitle(job.stage),
        job.message || "Trabalhando...",
        job.stage === "transcribing" && job.segments_done
          ? `${job.segments_done} trechos encontrados`
          : job.stage === "loading_model"
            ? "Isso pode levar um pouco na primeira vez (o modelo é baixado)."
            : "Aguarde...",
      );
      return;
    }

    if (job.status === "done") {
      setProgress(100, "Pronto!", "Transcrição concluída.", "Concluído");
      showResult(job);
      startBtn.disabled = false;
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      return;
    }

    if (job.status === "error") {
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      startBtn.disabled = !selectedFile;
      showError(job.error || job.message || "Erro durante a transcrição.");
    }
  }

  async function pollJob(jobId) {
    try {
      const res = await fetch(`/api/jobs/${jobId}`);
      if (!res.ok) throw new Error("Job não encontrado");
      const job = await res.json();
      handleJobUpdate(job);
      if (job.status === "running" || job.status === "queued") {
        setTimeout(() => pollJob(jobId), 1200);
      }
    } catch (e) {
      // keep trying a bit
      setTimeout(() => pollJob(jobId), 2000);
    }
  }

  function startEventStream(jobId) {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    try {
      const es = new EventSource(`/api/jobs/${jobId}/events`);
      eventSource = es;
      es.onmessage = (evt) => {
        try {
          const job = JSON.parse(evt.data);
          handleJobUpdate(job);
        } catch (e) {}
      };
      es.onerror = () => {
        // Fallback to polling
        if (eventSource) {
          eventSource.close();
          eventSource = null;
        }
        pollJob(jobId);
      };
    } catch (e) {
      pollJob(jobId);
    }
  }

  async function startJob() {
    if (!selectedFile) return;
    resetUIForNewJob();
    hide(errorSection);
    hide(resultSection);
    show(progressSection);
    setProgress(0, "A enviar o vídeo...", "A enviar o ficheiro para a app local.", "Envio");
    startBtn.disabled = true;
    progressModel.textContent = "Português de Portugal";

    const form = new FormData();
    form.append("file", selectedFile);
    form.append("model_size", FIXED_MODEL);
    form.append("language", FIXED_LANGUAGE);
    form.append("vad_filter", FIXED_VAD ? "true" : "false");
    form.append("beam_size", String(FIXED_BEAM));

    try {
      const res = await fetch("/api/jobs", { method: "POST", body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "Não foi possível iniciar a transcrição.");
      }
      currentJobId = data.job_id;
      setProgress(0, "Na fila...", "Ficheiro recebido. A iniciar...", "A iniciar");
      startEventStream(currentJobId);
    } catch (e) {
      startBtn.disabled = false;
      showError(e.message || "Falha ao enviar o arquivo.");
    }
  }

  // --- Events ---
  dropzone.addEventListener("click", (e) => {
    if (e.target.closest("#removeFileBtn")) return;
    fileInput.click();
  });
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", () => {
    const file = fileInput.files && fileInput.files[0];
    setFile(file || null);
  });

  removeFileBtn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    setFile(null);
  });

  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.remove("dragover");
    });
  });
  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) setFile(file);
  });

  startBtn.addEventListener("click", startJob);
  retryBtn.addEventListener("click", () => {
    hide(errorSection);
    if (selectedFile) startJob();
  });
  newJobBtn.addEventListener("click", () => {
    resetUIForNewJob();
    setFile(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      renderPreview();
    });
  });

  // Init
  checkHealth();
  setFile(null);
})();
