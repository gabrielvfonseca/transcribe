import { useEffect, useRef, useState } from 'react'
import { Upload, FileVideo, Download, Loader2, CheckCircle2, AlertCircle } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Toaster } from '@/components/ui/sonner'
import { cn, formatBytes, formatDuration } from '@/lib/utils'

type JobStatus = 'queued' | 'running' | 'done' | 'error'
type Job = {
  id: string
  status: JobStatus
  stage?: string
  message?: string
  percent?: number
  error?: string
  result?: { segments_count?: number; duration?: number; language?: string; model_sizes?: string[]; passes?: {model:string;segments_count:number}[] }
  files?: Record<string, string>
}

const STAGE: Record<string, string> = {
  queued: 'Queued',
  extracting: 'Preparing audio',
  loading_model: 'Loading model',
  transcribing: 'Transcribing',
  merging: 'Merging passes',
  post_processing: 'Refining text',
  llm_correcting: 'LLM correction',
  done: 'Done',
  error: 'Error',
}

export default function App() {
  const [file, setFile] = useState<File | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [showOptions, setShowOptions] = useState(false)
  const [multiPass, setMultiPass] = useState(true)
  const [modelSizes, setModelSizes] = useState('small,medium,large-v3')
  const [vocabulary, setVocabulary] = useState('Sardinha, António Padral')
  const [llmCorrect, setLlmCorrect] = useState(false)
  const [job, setJob] = useState<Job | null>(null)
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<{srt:string;txt:string}>({srt:'',txt:''})
  const [tab, setTab] = useState<'srt'|'txt'>('srt')
  const inputRef = useRef<HTMLInputElement>(null)
  const esRef = useRef<EventSource | null>(null)

  useEffect(() => () => { esRef.current?.close() }, [])

  useEffect(() => {
    const t = setTimeout(() => {
      toast('Made with <3 Gabriel')
    }, 1200)
    return () => clearTimeout(t)
  }, [])

  function onFiles(list: FileList | null) {
    const f = list?.[0]
    if (f) setFile(f)
  }

  function reset() {
    esRef.current?.close(); esRef.current = null
    setJob(null); setBusy(false); setPreview({srt:'',txt:''})
  }

  async function start() {
    if (!file) return
    reset(); setBusy(true)
    const fd = new FormData()
    fd.append('file', file)
    if (multiPass) {
      fd.append('model_sizes', modelSizes)
      fd.append('vocabulary', vocabulary)
      fd.append('llm_correct', String(llmCorrect))
    } else {
      fd.append('model_size', 'small')
      fd.append('language', 'pt')
    }
    try {
      const endpoint = multiPass ? '/api/jobs/multi' : '/api/jobs'
      const r = await fetch(endpoint, { method: 'POST', body: fd })
      const data = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`)
      subscribe(data.job_id)
    } catch (e: any) {
      setBusy(false)
      setJob({ id: '', status: 'error', error: e.message || 'Failed to start.' })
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
        if (j.status === 'done') { setBusy(false); es.close(); loadPreview(j.id) }
        else if (j.status === 'error') { setBusy(false); es.close() }
      } catch {}
    }
    es.onerror = async () => {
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

  const percent = Math.max(0, Math.min(100, job?.percent ?? 0))
  const stage = STAGE[job?.stage || ''] || 'Working'

  return (
    <div className="min-h-screen bg-background">
      <Toaster position="bottom-center" />
      <div className="mx-auto max-w-3xl px-4 py-10 md:py-16">
        <header className="mb-10 flex items-center gap-4">
          <img src="/logo.png" alt="Transcribe" className="h-12 w-12 rounded-xl ring-1 ring-border" />
          <div>
            <h1 className="font-serif text-3xl font-semibold tracking-tight">Transcribe</h1>
            <p className="text-sm text-muted-foreground">Video to subtitles, locally.</p>
          </div>
        </header>

        <Card>
          <CardContent className="p-6 space-y-5">
            <div
              onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => { e.preventDefault(); setDragOver(false); onFiles(e.dataTransfer.files) }}
              onClick={() => inputRef.current?.click()}
              className={cn(
                "cursor-pointer rounded-lg border-2 border-dashed p-8 text-center transition-colors",
                dragOver ? "border-primary bg-accent" : "border-border hover:border-primary/40 hover:bg-muted/40"
              )}
            >
              <input ref={inputRef} type="file" className="hidden" accept="video/*,audio/*,.mkv,.mp4,.mov,.avi,.webm,.m4v,.mp3,.wav,.m4a" onChange={(e) => onFiles(e.target.files)} />
              <Upload className="mx-auto mb-3 h-5 w-5 text-muted-foreground" />
              <p className="text-sm font-medium">Drop a video here or click to browse</p>
              <p className="mt-1 text-xs text-muted-foreground">MP4, MOV, MKV, AVI, MP3, WAV</p>
            </div>

            {file && (
              <div className="flex items-center justify-between rounded-md border bg-muted/30 px-4 py-3">
                <div className="flex items-center gap-3 min-w-0">
                  <FileVideo className="h-4 w-4 text-muted-foreground shrink-0" />
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{file.name}</p>
                    <p className="text-xs text-muted-foreground">{formatBytes(file.size)}</p>
                  </div>
                </div>
                <Button variant="ghost" size="sm" onClick={() => setFile(null)}>Remove</Button>
              </div>
            )}

            <div>
              <button type="button" onClick={() => setShowOptions(!showOptions)} className="text-sm text-muted-foreground hover:text-foreground">
                {showOptions ? 'Hide options' : 'Options'}
              </button>
              {showOptions && (
                <div className="mt-4 space-y-4 rounded-md border bg-muted/20 p-4">
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <Label className="text-sm">Multi-pass</Label>
                      <p className="text-xs text-muted-foreground">Higher accuracy, slower.</p>
                    </div>
                    <Switch checked={multiPass} onCheckedChange={setMultiPass} />
                  </div>
                  {multiPass && (
                    <div className="space-y-2">
                      <Label htmlFor="models" className="text-sm">Models</Label>
                      <Input id="models" value={modelSizes} onChange={(e) => setModelSizes(e.target.value)} placeholder="small,medium,large-v3" />
                    </div>
                  )}
                  <div className="space-y-2">
                    <Label htmlFor="vocab" className="text-sm">Vocabulary</Label>
                    <Input id="vocab" value={vocabulary} onChange={(e) => setVocabulary(e.target.value)} placeholder="Names, terms" />
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <Label className="text-sm">LLM correction</Label>
                      <p className="text-xs text-muted-foreground">Optional. Requires a local LLM endpoint.</p>
                    </div>
                    <Switch checked={llmCorrect} onCheckedChange={setLlmCorrect} />
                  </div>
                </div>
              )}
            </div>

            <Button onClick={start} disabled={!file || busy} className="w-full sm:w-auto">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
              {busy ? 'Transcribing…' : 'Transcribe'}
            </Button>
          </CardContent>
        </Card>

        {job && (job.status === 'queued' || job.status === 'running') && (
          <Card className="mt-6">
            <CardContent className="p-6">
              <div className="flex items-center justify-between gap-4 mb-3">
                <div>
                  <p className="text-sm font-medium">{stage}</p>
                  <p className="text-xs text-muted-foreground mt-0.5">{job.message || 'Please wait…'}</p>
                </div>
                <span className="text-sm tabular-nums text-muted-foreground">{percent}%</span>
              </div>
              <Progress value={percent} />
            </CardContent>
          </Card>
        )}

        {job?.status === 'error' && (
          <Card className="mt-6 border-neutral-300 bg-muted/40">
            <CardContent className="p-6 flex items-start gap-3">
              <AlertCircle className="h-4 w-4 text-foreground mt-0.5 shrink-0" />
              <div>
                <p className="text-sm font-medium text-foreground">Something went wrong</p>
                <p className="text-sm text-muted-foreground mt-1">{job.error || job.message}</p>
              </div>
            </CardContent>
          </Card>
        )}

        {job?.status === 'done' && (
          <Card className="mt-6">
            <CardContent className="p-6 space-y-5">
              <div className="flex items-start justify-between gap-4">
                <div className="flex items-start gap-3">
                  <CheckCircle2 className="h-5 w-5 text-foreground mt-0.5" />
                  <div>
                    <p className="font-medium">Done</p>
                    <p className="text-sm text-muted-foreground mt-0.5">
                      {[
                        job.result?.segments_count != null ? `${job.result.segments_count} segments` : null,
                        job.result?.duration ? formatDuration(job.result.duration) : null,
                        job.result?.model_sizes?.length ? job.result.model_sizes.join(' + ') : null,
                      ].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                </div>
                <Button variant="ghost" size="sm" onClick={() => { reset(); setFile(null) }}>New</Button>
              </div>

              <div className="grid gap-2 sm:grid-cols-2">
                {[
                  { kind: 'jsx', label: 'After Effects (.jsx)' },
                  { kind: 'srt', label: 'Subtitles (.srt)' },
                  { kind: 'txt', label: 'Text (.txt)' },
                  { kind: 'vtt', label: 'WebVTT (.vtt)' },
                ].map((d) => (
                  <a key={d.kind} href={`/api/jobs/${job.id}/download/${d.kind}`} download className="flex items-center justify-between rounded-md border px-4 py-3 text-sm hover:bg-muted/40 transition">
                    <span>{d.label}</span>
                    <Download className="h-4 w-4 text-muted-foreground" />
                  </a>
                ))}
              </div>

              <div>
                <div className="mb-2 flex gap-2">
                  {(['srt','txt'] as const).map((t) => (
                    <button key={t} onClick={() => setTab(t)} className={cn("rounded-md px-3 py-1.5 text-xs", tab===t ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground")}>
                      {t.toUpperCase()}
                    </button>
                  ))}
                </div>
                <pre className="max-h-72 overflow-auto rounded-md border bg-muted/30 p-4 text-xs leading-relaxed whitespace-pre-wrap font-mono">
                  {preview[tab] || 'Loading preview…'}
                </pre>
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  )
}
