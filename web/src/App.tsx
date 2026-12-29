import { useEffect, useMemo, useRef, useState } from 'react'
import { Upload, FileVideo, Download, Sparkles, RotateCcw, Wand2, CheckCircle2, AlertCircle, Loader2, ChevronDown } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Progress } from '@/components/ui/progress'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { cn, formatBytes, formatDuration } from '@/lib/utils'

type JobStatus = 'queued' | 'running' | 'done' | 'error'
type Job = {
  id: string
  status: JobStatus
  stage?: string
  message?: string
  percent?: number
  error?: string
  result?: { segments_count?: number; duration?: number; language?: string; model_sizes?: string[]; passes?: {model:string;segments_count:number}[]; llm_corrected?: boolean }
  files?: Record<string, string>
}

const STAGE_LABEL: Record<string, string> = {
  queued: 'Na fila',
  extracting: 'A preparar o áudio',
  loading_model: 'A carregar o modelo',
  transcribing: 'A transcrever',
  merging: 'A combinar modelos',
  post_processing: 'A corrigir texto',
  llm_correcting: 'Correção por LLM',
  pass_done: 'Passe concluído',
  done: 'Concluído',
  error: 'Erro',
}

export default function App() {
  const [file, setFile] = useState<File | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [mode, setMode] = useState<'standard' | 'multi'>('multi')
  const [modelSizes, setModelSizes] = useState('small,medium,large-v3')
  const [vocabulary, setVocabulary] = useState('Sardinha, António Padral')
  const [llmCorrect, setLlmCorrect] = useState(false)
  const [llmModel, setLlmModel] = useState('llama3.2')
  const [llmContext, setLlmContext] = useState('Podcast português sobre hóquei em patins')
  const [job, setJob] = useState<Job | null>(null)
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<{srt:string;txt:string}>({srt:'',txt:''})
  const [previewTab, setPreviewTab] = useState<'srt'|'txt'>('srt')
  const [health, setHealth] = useState<{ok?:boolean;msg:string}>({msg:'A verificar o sistema...'})
  const [correctJobId, setCorrectJobId] = useState('')
  const [correctBusy, setCorrectBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const esRef = useRef<EventSource | null>(null)

  useEffect(() => { checkHealth() }, [])
  useEffect(() => () => { esRef.current?.close() }, [])

  async function checkHealth() {
    try {
      const r = await fetch('/api/health')
      const d = await r.json()
      if (d.ok) setHealth({ok:true, msg:'Sistema pronto'})
      else {
        const parts = []
        if (d.ffmpeg && !d.ffmpeg.ok) parts.push('FFmpeg em falta')
        if (d.faster_whisper && !d.faster_whisper.ok) parts.push('faster-whisper em falta')
        setHealth({ok:false, msg: parts.join(' · ') || 'Problema no sistema'})
      }
    } catch { setHealth({ok:false, msg:'Servidor local indisponível'}) }
  }

  function onFiles(list: FileList | null) {
    const f = list?.[0]
    if (f) setFile(f)
  }

  function reset() {
    esRef.current?.close()
    esRef.current = null
    setJob(null)
    setBusy(false)
    setPreview({srt:'',txt:''})
    setNotice(null)
  }

  async function startTranscription() {
    if (!file) return
    reset()
    setBusy(true)
    const fd = new FormData()
    fd.append('file', file)
    if (mode === 'multi') {
      fd.append('model_sizes', modelSizes)
      fd.append('vocabulary', vocabulary)
      fd.append('llm_correct', String(llmCorrect))
      fd.append('llm_model', llmModel)
      fd.append('llm_context', llmContext)
    } else {
      fd.append('model_size', 'small')
      fd.append('language', 'pt')
    }
    try {
      const endpoint = mode === 'multi' ? '/api/jobs/multi' : '/api/jobs'
      const r = await fetch(endpoint, { method: 'POST', body: fd })
      const data = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(data.detail || `Erro HTTP ${r.status}`)
      subscribe(data.job_id)
    } catch (e: any) {
      setBusy(false)
      setJob({ id: '', status: 'error', error: e.message || 'Falha ao iniciar.' })
    }
  }

  function subscribe(jobId: string) {
    esRef.current?.close()
    const es = new EventSource(`/api/jobs/${jobId}/events`)
    esRef.current = es
    es.onmessage = (ev) => {
      try {
        const j: Job = JSON.parse(ev.data)
        setJob(j)
        if (j.status === 'done') {
          setBusy(false)
          es.close()
          loadPreview(j.id)
        } else if (j.status === 'error') {
          setBusy(false)
          es.close()
        }
      } catch {}
    }
    es.onerror = async () => {
      // fallback poll once
      try {
        const r = await fetch(`/api/jobs/${jobId}`)
        if (r.ok) {
          const j: Job = await r.json()
          setJob(j)
          if (j.status === 'done') { setBusy(false); loadPreview(j.id); es.close() }
          if (j.status === 'error') { setBusy(false); es.close() }
        }
      } catch {}
    }
  }

  async function loadPreview(jobId: string) {
    try {
      const r = await fetch(`/api/jobs/${jobId}/preview`)
      if (!r.ok) return
      const d = await r.json()
      setPreview({ srt: d.srt || '', txt: d.txt || '' })
    } catch {}
  }

  async function applyCorrection() {
    const id = (correctJobId || job?.id || '').trim()
    if (!id) return
    setCorrectBusy(true)
    setNotice(null)
    const fd = new FormData()
    fd.append('vocabulary', vocabulary)
    fd.append('llm_correct', String(llmCorrect))
    fd.append('llm_model', llmModel)
    fd.append('llm_context', llmContext)
    try {
      const r = await fetch(`/api/jobs/${id}/correct`, { method: 'POST', body: fd })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(d.detail || `Erro HTTP ${r.status}`)
      setNotice(`Correção aplicada (${d.segments_count} segmentos).`)
      // refresh job/preview
      try {
        const jr = await fetch(`/api/jobs/${id}`)
        if (jr.ok) setJob(await jr.json())
      } catch {
        setJob((prev) => prev && prev.id === id ? { ...prev, result: { ...(prev.result||{}), segments_count: d.segments_count, llm_corrected: d.llm_corrected } } : prev)
      }
      await loadPreview(id)
      if (!correctJobId) setCorrectJobId(id)
    } catch (e: any) {
      setNotice(`Erro: ${e.message || e}`)
    } finally {
      setCorrectBusy(false)
    }
  }

  const percent = Math.max(0, Math.min(100, job?.percent ?? 0))
  const stageLabel = STAGE_LABEL[job?.stage || ''] || (job?.status === 'queued' ? 'Na fila' : 'A trabalhar')

  return (
    <div className="min-h-screen bg-background">
      <div className="mx-auto max-w-6xl px-4 py-8 md:py-12">
        {/* Header */}
        <header className="mb-8 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div className="flex items-start gap-4">
            <img src="/logo.png" alt="Transcribe" className="h-14 w-14 rounded-2xl shadow-sm ring-1 ring-border md:h-16 md:w-16" />
            <div>
              <div className="mb-2 flex items-center gap-2">
                <Badge variant="secondary" className="font-medium">Local</Badge>
                <span className={cn("inline-flex items-center gap-1.5 text-xs", health.ok === false ? "text-red-600" : health.ok ? "text-emerald-700" : "text-muted-foreground")}>
                  <span className={cn("h-2 w-2 rounded-full", health.ok === false ? "bg-red-500" : health.ok ? "bg-emerald-500" : "bg-amber-400 animate-pulse")} />
                  {health.msg}
                </span>
              </div>
              <h1 className="font-serif text-4xl font-semibold tracking-tight text-foreground md:text-5xl">Transcribe</h1>
              <p className="mt-2 max-w-2xl text-muted-foreground">
                Transcreva vídeos em português de Portugal, localmente. Gere legendas editáveis para o After Effects.
              </p>
            </div>
          </div>
        </header>

        <div className="grid gap-6 lg:grid-cols-[1.4fr_1fr]">
          {/* Left: upload + options */}
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2"><span className="flex h-7 w-7 items-center justify-center rounded-full bg-accent text-sm text-accent-foreground">1</span> Vídeo e opções</CardTitle>
              <CardDescription>Escolha o ficheiro e o modo de transcrição.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              {/* Dropzone */}
              <div
                onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); onFiles(e.dataTransfer.files) }}
                onClick={() => inputRef.current?.click()}
                className={cn(
                  "group cursor-pointer rounded-lg border-2 border-dashed p-8 text-center transition-colors",
                  dragOver ? "border-primary bg-accent" : "border-border hover:border-primary/50 hover:bg-muted/50"
                )}
              >
                <input ref={inputRef} type="file" className="hidden" accept="video/*,audio/*,.mkv,.mp4,.mov,.avi,.webm,.m4v,.mp3,.wav,.m4a" onChange={(e) => onFiles(e.target.files)} />
                <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-accent text-primary">
                  <Upload className="h-5 w-5" />
                </div>
                <p className="text-sm font-medium">Clique para escolher <span className="text-muted-foreground font-normal">ou arraste o vídeo aqui</span></p>
                <p className="mt-1 text-xs text-muted-foreground">MP4, MOV, MKV, AVI, MP3, WAV…</p>
              </div>

              {file && (
                <div className="flex items-center justify-between rounded-md border bg-muted/30 px-4 py-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="flex h-10 w-10 items-center justify-center rounded-md bg-accent text-primary"><FileVideo className="h-5 w-5" /></div>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{file.name}</p>
                      <p className="text-xs text-muted-foreground">{formatBytes(file.size)}</p>
                    </div>
                  </div>
                  <Button variant="ghost" size="sm" onClick={(e) => { e.stopPropagation(); setFile(null) }}>Trocar</Button>
                </div>
              )}

              <div className="h-px bg-border" />

              {/* Mode */}
              <div className="space-y-3">
                <Label>Modo</Label>
                <div className="grid grid-cols-2 gap-3">
                  <button type="button" onClick={() => setMode('multi')} className={cn("rounded-md border p-3 text-left transition", mode==='multi' ? "border-primary bg-accent" : "border-border hover:bg-muted/40")}>
                    <p className="text-sm font-medium">Multi-passe <Badge variant="success" className="ml-1">Recomendado</Badge></p>
                    <p className="mt-1 text-xs text-muted-foreground">Vários modelos + consenso + correções</p>
                  </button>
                  <button type="button" onClick={() => setMode('standard')} className={cn("rounded-md border p-3 text-left transition", mode==='standard' ? "border-primary bg-accent" : "border-border hover:bg-muted/40")}>
                    <p className="text-sm font-medium">Rápido</p>
                    <p className="mt-1 text-xs text-muted-foreground">Um modelo (small), mais veloz</p>
                  </button>
                </div>
              </div>

              {mode === 'multi' && (
                <div className="space-y-4 rounded-md border bg-muted/20 p-4">
                  <div className="space-y-2">
                    <Label htmlFor="models">Modelos (ordem: base → referência)</Label>
                    <Input id="models" value={modelSizes} onChange={(e) => setModelSizes(e.target.value)} placeholder="small,medium,large-v3" />
                    <p className="text-xs text-muted-foreground">Ex.: <code>small,medium,large-v3</code>. O último é a referência de tempo.</p>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="vocab">Vocabulário / nomes próprios</Label>
                    <Input id="vocab" value={vocabulary} onChange={(e) => setVocabulary(e.target.value)} placeholder="Sardinha, António Padral" />
                    <p className="text-xs text-muted-foreground">Lista separada por vírgulas. Suporta <code>ouvido=Correto</code>.</p>
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <Label htmlFor="llm" className="text-sm">Correção por LLM (contexto)</Label>
                      <p className="text-xs text-muted-foreground">Usa um endpoint OpenAI-compatível (ex.: Ollama local). Opcional.</p>
                    </div>
                    <Switch id="llm" checked={llmCorrect} onCheckedChange={setLlmCorrect} />
                  </div>
                  {llmCorrect && (
                    <div className="grid gap-3 md:grid-cols-2">
                      <div className="space-y-2">
                        <Label htmlFor="llmModel">Modelo LLM</Label>
                        <Input id="llmModel" value={llmModel} onChange={(e) => setLlmModel(e.target.value)} placeholder="llama3.2" />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="llmCtx">Contexto</Label>
                        <Input id="llmCtx" value={llmContext} onChange={(e) => setLlmContext(e.target.value)} placeholder="Tema, nomes, domínio..." />
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div className="flex items-center gap-3 pt-2">
                <Button onClick={startTranscription} disabled={!file || busy} size="lg" className="min-w-44">
                  {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                  {busy ? 'A transcrever...' : 'Criar legendas'}
                </Button>
                {file && !busy && <span className="text-sm text-muted-foreground">Pronto para começar.</span>}
              </div>
            </CardContent>
          </Card>
          {/* Right: info + correction */}
          <div className="space-y-6">
            <Card>
              <CardHeader>
                <CardTitle>O que vai receber</CardTitle>
                <CardDescription>Ficheiros prontos a usar.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {[
                  { tag: 'AE', title: 'After Effects (.jsx)', desc: 'Composição com camadas de texto editáveis.' },
                  { tag: 'SRT', title: 'Legenda .srt', desc: 'Compatível com Premiere e outros editores.' },
                  { tag: 'TXT', title: 'Texto completo', desc: 'Transcrição simples para revisão.' },
                  { tag: 'VTT', title: 'Legenda .vtt', desc: 'Para web/players.' },
                ].map((it) => (
                  <div key={it.tag} className="flex gap-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-muted text-xs font-bold text-foreground">{it.tag}</div>
                    <div>
                      <p className="text-sm font-medium">{it.title}</p>
                      <p className="text-xs text-muted-foreground">{it.desc}</p>
                    </div>
                  </div>
                ))}
                <div className="rounded-md bg-accent/60 p-3 text-xs text-accent-foreground">
                  <span className="font-medium">After Effects:</span> File &gt; Scripts &gt; Run Script File… e escolha o <code>.jsx</code>.
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2"><Wand2 className="h-4 w-4" /> Corrigir um job existente</CardTitle>
                <CardDescription>Reaplica vocabulário/correções (e LLM opcional) sem re-transcrever.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="space-y-2">
                  <Label htmlFor="jobId">Job ID</Label>
                  <Input id="jobId" value={correctJobId} onChange={(e) => setCorrectJobId(e.target.value)} placeholder={job?.id || "ex.: e8ce20eda95d"} />
                </div>
                <Button variant="outline" onClick={applyCorrection} disabled={correctBusy || (!correctJobId && !job?.id)} className="w-full">
                  {correctBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Wand2 className="h-4 w-4" />}
                  Aplicar correção
                </Button>
                {notice && <p className={cn("text-xs", notice.startsWith('Erro') ? "text-red-600" : "text-emerald-700")}>{notice}</p>}
              </CardContent>
            </Card>
          </div>
        </div>

        {/* Progress */}
        {job && (job.status === 'queued' || job.status === 'running') && (
          <Card className="mt-6">
            <CardContent className="p-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Andamento</p>
                  <h2 className="mt-1 text-xl font-semibold">{stageLabel}</h2>
                  <p className="mt-1 text-sm text-muted-foreground">{job.message || 'Aguarde um momento…'}</p>
                </div>
                <div className="text-right">
                  <span className="font-serif text-3xl font-semibold text-primary">{percent}%</span>
                </div>
              </div>
              <div className="mt-4">
                <Progress value={percent} />
              </div>
              <div className="mt-2 flex justify-between text-xs text-muted-foreground">
                <span>{job.id ? `Job ${job.id}` : ''}</span>
                <span>{mode === 'multi' ? `Multi-passe: ${modelSizes}` : 'Modelo: small'}</span>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Error */}
        {job?.status === 'error' && (
          <Card className="mt-6 border-red-200 bg-red-50/50">
            <CardContent className="flex items-start gap-3 p-6">
              <AlertCircle className="mt-0.5 h-5 w-5 text-red-600" />
              <div>
                <p className="font-medium text-red-900">Ocorreu um erro</p>
                <p className="mt-1 text-sm text-red-700">{job.error || job.message}</p>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Result */}
        {job?.status === 'done' && (
          <Card className="mt-6">
            <CardHeader className="flex-row items-start justify-between space-y-0">
              <div>
                <div className="mb-2 flex items-center gap-2">
                  <CheckCircle2 className="h-5 w-5 text-emerald-600" />
                  <Badge variant="success">Pronto</Badge>
                  {job.result?.llm_corrected && <Badge variant="secondary">LLM</Badge>}
                </div>
                <CardTitle className="text-2xl font-serif">Legendas prontas</CardTitle>
                <CardDescription className="mt-1">
                  {[
                    job.result?.segments_count != null ? `${job.result.segments_count} segmentos` : null,
                    job.result?.duration ? formatDuration(job.result.duration) : null,
                    job.result?.language ? `idioma: ${job.result.language}` : null,
                    job.result?.model_sizes?.length ? `modelos: ${job.result.model_sizes.join(', ')}` : null,
                  ].filter(Boolean).join(' · ')}
                </CardDescription>
                {job.result?.passes && job.result.passes.length > 0 && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    Passes: {job.result.passes.map(p => `${p.model} (${p.segments_count})`).join(' → ')}
                  </p>
                )}
              </div>
              <Button variant="ghost" onClick={() => { reset(); setFile(null) }}><RotateCcw className="h-4 w-4" /> Novo vídeo</Button>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="grid gap-3 sm:grid-cols-2">
                {[
                  { kind: 'jsx', label: 'After Effects (.jsx)', desc: 'Legendas editáveis no AE', primary: true },
                  { kind: 'srt', label: 'Legenda (.srt)', desc: 'Para Premiere/editores', primary: false },
                  { kind: 'txt', label: 'Texto (.txt)', desc: 'Transcrição simples', primary: false },
                  { kind: 'vtt', label: 'Legenda (.vtt)', desc: 'Para web', primary: false },
                ].map((d) => (
                  <a
                    key={d.kind}
                    href={`/api/jobs/${job.id}/download/${d.kind}`}
                    download
                    className={cn(
                      "flex items-center justify-between rounded-md border p-4 transition hover:shadow-sm",
                      d.primary ? "border-primary/30 bg-accent" : "hover:bg-muted/40"
                    )}
                  >
                    <div className="flex items-center gap-3">
                      <div className={cn("flex h-9 w-9 items-center justify-center rounded-md text-xs font-bold", d.primary ? "bg-primary text-primary-foreground" : "bg-muted")}>{d.kind.toUpperCase()}</div>
                      <div>
                        <p className="text-sm font-medium">{d.label}</p>
                        <p className="text-xs text-muted-foreground">{d.desc}</p>
                      </div>
                    </div>
                    <Download className="h-4 w-4 text-muted-foreground" />
                  </a>
                ))}
              </div>

              {/* Preview */}
              <div>
                <div className="mb-2 flex items-center gap-2">
                  <button onClick={() => setPreviewTab('srt')} className={cn("rounded-md px-3 py-1.5 text-sm", previewTab==='srt' ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground")}>SRT</button>
                  <button onClick={() => setPreviewTab('txt')} className={cn("rounded-md px-3 py-1.5 text-sm", previewTab==='txt' ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground")}>Texto</button>
                </div>
                <pre className="max-h-72 overflow-auto rounded-md border bg-muted/30 p-4 text-xs leading-relaxed whitespace-pre-wrap font-mono">
                  {preview[previewTab] || 'A carregar prévia…'}
                </pre>
              </div>
            </CardContent>
          </Card>
        )}

        <footer className="mt-10 pb-4 text-center text-xs text-muted-foreground">
          Tudo corre localmente no seu Mac · FFmpeg + faster-whisper
        </footer>
      </div>
    </div>
  )
}
