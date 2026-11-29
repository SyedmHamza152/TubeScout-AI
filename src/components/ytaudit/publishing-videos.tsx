"use client";

import { useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, resolveStorageUrl, uploadToStorage } from "@/lib/api";
import {
  fmtBytes, fmtDuration, parseTags, type Notify, type Privacy, type PubData, type PubVideo,
} from "@/lib/publishing-types";
import { cn } from "@/lib/utils";
import { EmptyState } from "./bits";
import { ScheduleDialog } from "./publishing-schedule-dialog";
import { CalendarClock, Film, ImageIcon, Pencil, Play, Trash2, UploadCloud } from "lucide-react";

const VIDEO_STATUS_STYLE: Record<string, string> = {
  ready: "bg-emerald-100 text-emerald-800",
  generating: "bg-amber-100 text-amber-800",
  uploading: "bg-amber-100 text-amber-800",
  failed: "bg-red-100 text-red-800",
};

function UploadCard({ data, reload, notify }: { data: PubData; reload: () => void; notify: Notify }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("");
  const [privacy, setPrivacy] = useState<Privacy>("public");
  const [projectId, setProjectId] = useState("none");
  const [progress, setProgress] = useState<number | null>(null);
  const [phase, setPhase] = useState<string>("");
  const input = useRef<HTMLInputElement>(null);
  const maxMb = data.overview?.max_video_mb ?? 512;

  function choose(f: File | null) {
    if (!f) return;
    if (f.size > maxMb * 1024 * 1024) { notify(`That file is larger than ${maxMb} MB.`, "error"); return; }
    setFile(f);
    if (!title) setTitle(f.name.replace(/\.[^.]+$/, "").slice(0, 100));
  }

  async function start() {
    if (!file) return;
    setProgress(0);
    setPhase("Preparing upload…");
    try {
      const init = await api.post<{ video: PubVideo; upload: { url: string; method: string; headers: Record<string, string> } }>(
        "/publishing/videos/upload-init",
        {
          filename: file.name, size_bytes: file.size, title, description, tags: parseTags(tags), privacy,
          project_id: projectId === "none" ? null : projectId,
        });
      setPhase("Uploading to cloud storage…");
      await uploadToStorage(init.upload, file, setProgress);
      setPhase("Verifying…");
      await api.post(`/publishing/videos/${init.video.id}/complete`);
      notify("Video uploaded and ready to schedule.");
      setFile(null); setTitle(""); setDescription(""); setTags("");
      reload();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Upload failed", "error");
      reload();
    } finally {
      setProgress(null);
      setPhase("");
    }
  }

  const busy = progress !== null;
  return (
    <Card>
      <CardHeader className="pb-2"><CardTitle className="text-sm">Upload a finished video</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => { e.preventDefault(); choose(e.dataTransfer.files?.[0] ?? null); }}
          onClick={() => !busy && input.current?.click()}
          className={cn("flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed px-4 py-8 text-center hover:bg-stone-50", busy && "pointer-events-none opacity-60")}>
          <UploadCloud className="mb-2 h-6 w-6 text-indigo-600" />
          <p className="text-sm font-medium">{file ? file.name : "Drop a video here or click to browse"}</p>
          <p className="text-xs text-muted-foreground">
            {file ? fmtBytes(file.size) : `MP4, MOV, WebM, MKV or AVI · up to ${maxMb} MB · made with any external video tool`}
          </p>
          <input ref={input} type="file" accept=".mp4,.mov,.m4v,.webm,.mkv,.avi,video/*" className="hidden"
            onChange={(e) => { choose(e.target.files?.[0] ?? null); e.target.value = ""; }} />
        </div>

        {file ? (
          <div className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1"><Label className="text-xs">Title *</Label>
                <Input value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} /></div>
              <div className="space-y-1"><Label className="text-xs">Linked product project (optional)</Label>
                <Select value={projectId} onValueChange={setProjectId}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">None</SelectItem>
                    {data.projects.map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
                  </SelectContent>
                </Select></div>
            </div>
            <div className="space-y-1"><Label className="text-xs">Description</Label>
              <Textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} /></div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1"><Label className="text-xs">Tags (comma separated)</Label>
                <Input value={tags} onChange={(e) => setTags(e.target.value)} /></div>
              <div className="space-y-1"><Label className="text-xs">Default visibility</Label>
                <Select value={privacy} onValueChange={(v) => setPrivacy(v as Privacy)}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="public">Public</SelectItem>
                    <SelectItem value="unlisted">Unlisted</SelectItem>
                    <SelectItem value="private">Private</SelectItem>
                  </SelectContent>
                </Select></div>
            </div>
            {busy ? (
              <div className="space-y-1">
                <Progress value={Math.round((progress ?? 0) * 100)} />
                <p className="text-xs text-muted-foreground">{phase} {Math.round((progress ?? 0) * 100)}%</p>
              </div>
            ) : (
              <div className="flex gap-2">
                <Button size="sm" className="bg-indigo-600 hover:bg-indigo-700" disabled={!title.trim()} onClick={start}>Upload video</Button>
                <Button size="sm" variant="outline" onClick={() => setFile(null)}>Clear</Button>
              </div>
            )}
          </div>
        ) : null}
        {data.overview?.storage === "local" ? (
          <p className="text-[11px] text-amber-700">Cloud storage is not configured: files are stored on the server disk (development mode). Set the R2_* variables to use Cloudflare R2.</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function EditVideoDialog({ video, onClose, reload, notify }: { video: PubVideo | null; onClose: () => void; reload: () => void; notify: Notify }) {
  const [form, setForm] = useState<{ id: string; title: string; description: string; tags: string; privacy: Privacy } | null>(null);
  const [busy, setBusy] = useState(false);
  // sync form when a different video is opened
  if (video && form?.id !== video.id) {
    setForm({ id: video.id, title: video.title, description: video.description, tags: video.tags.join(", "), privacy: video.privacy });
  }
  if (!video && form) setForm(null);

  async function save() {
    if (!form) return;
    setBusy(true);
    try {
      await api.put(`/publishing/videos/${form.id}`, { title: form.title, description: form.description, tags: parseTags(form.tags), privacy: form.privacy });
      notify("Video details saved."); onClose(); reload();
    } catch (err) { notify(err instanceof Error ? err.message : "Save failed", "error"); }
    finally { setBusy(false); }
  }

  return (
    <Dialog open={video !== null} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Edit video details</DialogTitle>
          <DialogDescription>These are the defaults used when you schedule this video. Each schedule can still override them.</DialogDescription>
        </DialogHeader>
        {form ? (
          <div className="space-y-3">
            <div className="space-y-1"><Label className="text-xs">Title</Label>
              <Input value={form.title} maxLength={100} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
            <div className="space-y-1"><Label className="text-xs">Description</Label>
              <Textarea rows={4} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
            <div className="space-y-1"><Label className="text-xs">Tags</Label>
              <Input value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} /></div>
            <div className="space-y-1"><Label className="text-xs">Visibility</Label>
              <Select value={form.privacy} onValueChange={(v) => setForm({ ...form, privacy: v as Privacy })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="public">Public</SelectItem>
                  <SelectItem value="unlisted">Unlisted</SelectItem>
                  <SelectItem value="private">Private</SelectItem>
                </SelectContent>
              </Select></div>
          </div>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button className="bg-indigo-600 hover:bg-indigo-700" onClick={save} disabled={busy || !form?.title.trim()}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function PublishingVideos({ data, reload, notify }: { data: PubData; reload: () => void; notify: Notify }) {
  const [preview, setPreview] = useState<PubVideo | null>(null);
  const [scheduling, setScheduling] = useState<PubVideo | null>(null);
  const [editing, setEditing] = useState<PubVideo | null>(null);
  const thumbTarget = useRef<string | null>(null);
  const thumbInput = useRef<HTMLInputElement>(null);

  async function remove(v: PubVideo) {
    if (!window.confirm(`Delete “${v.title}”? The file is removed from storage.`)) return;
    try { await api.delete(`/publishing/videos/${v.id}`); notify("Video deleted."); reload(); }
    catch (err) { notify(err instanceof Error ? err.message : "Delete failed", "error"); }
  }

  async function setThumb(file: File | null) {
    const id = thumbTarget.current;
    if (!file || !id) return;
    try {
      const fd = new FormData();
      fd.append("file", file);
      await api.postForm(`/publishing/videos/${id}/thumbnail`, fd);
      notify("Thumbnail updated."); reload();
    } catch (err) { notify(err instanceof Error ? err.message : "Thumbnail upload failed", "error"); }
  }

  return (
    <div className="space-y-4">
      <UploadCard data={data} reload={reload} notify={notify} />

      <input ref={thumbInput} type="file" accept="image/jpeg,image/png" className="hidden"
        onChange={(e) => { setThumb(e.target.files?.[0] ?? null); e.target.value = ""; }} />

      {data.videos.length === 0 ? (
        <EmptyState title="No videos yet" hint="Upload a finished video above, or generate one from a project's images." />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {data.videos.map((v) => (
            <Card key={v.id} className="overflow-hidden py-0">
              <button type="button" disabled={v.status !== "ready"} onClick={() => setPreview(v)}
                className="relative flex aspect-video w-full items-center justify-center bg-stone-900">
                {v.thumbnail_url ? (
                   
                  <img src={resolveStorageUrl(v.thumbnail_url)} alt="" className="h-full w-full object-cover" />
                ) : <Film className="h-8 w-8 text-stone-500" />}
                {v.status === "ready" ? (
                  <span className="absolute inset-0 flex items-center justify-center bg-black/20 opacity-0 transition hover:opacity-100">
                    <Play className="h-9 w-9 text-white" />
                  </span>
                ) : null}
                {v.duration_seconds ? (
                  <span className="absolute bottom-1 right-1 rounded bg-black/70 px-1 text-[10px] text-white">{fmtDuration(v.duration_seconds)}</span>
                ) : null}
              </button>
              <CardContent className="space-y-2 pb-4 pt-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="line-clamp-2 text-sm font-medium">{v.title}</p>
                  <Badge className={cn("shrink-0 text-[11px]", VIDEO_STATUS_STYLE[v.status])}>
                    {v.status === "generating" ? "Generating…" : v.status}
                  </Badge>
                </div>
                <p className="text-xs text-muted-foreground">
                  {v.source === "generated" ? "Auto-generated" : "Uploaded"} · {fmtBytes(v.size_bytes)} · <span className="capitalize">{v.privacy}</span>
                </p>
                {v.error ? <p className="text-xs text-red-700">{v.error}</p> : null}
                <div className="flex flex-wrap gap-1">
                  <Button size="sm" className="bg-indigo-600 hover:bg-indigo-700" disabled={v.status !== "ready"} onClick={() => setScheduling(v)}>
                    <CalendarClock className="mr-1 h-3 w-3" /> Schedule
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => setEditing(v)}><Pencil className="h-3 w-3" /></Button>
                  <Button size="sm" variant="outline" title="Set thumbnail" disabled={v.status !== "ready"}
                    onClick={() => { thumbTarget.current = v.id; thumbInput.current?.click(); }}>
                    <ImageIcon className="h-3 w-3" />
                  </Button>
                  <Button size="sm" variant="outline" className="text-red-700" onClick={() => remove(v)}><Trash2 className="h-3 w-3" /></Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={preview !== null} onOpenChange={(o) => { if (!o) setPreview(null); }}>
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle className="truncate">{preview?.title}</DialogTitle>
            <DialogDescription>Preview before publishing.</DialogDescription>
          </DialogHeader>
          {preview?.preview_url ? (
            <video key={preview.id} src={resolveStorageUrl(preview.preview_url)} controls autoPlay className="max-h-[70vh] w-full rounded-md bg-black" />
          ) : null}
        </DialogContent>
      </Dialog>

      <ScheduleDialog open={scheduling !== null} onOpenChange={(o) => { if (!o) setScheduling(null); }}
        channels={data.yt?.channels ?? []} video={scheduling} onDone={reload} notify={notify} />
      <EditVideoDialog video={editing} onClose={() => setEditing(null)} reload={reload} notify={notify} />
    </div>
  );
}
