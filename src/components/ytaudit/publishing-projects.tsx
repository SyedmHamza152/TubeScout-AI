"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, resolveStorageUrl } from "@/lib/api";
import { ANGLES, parseTags, type Notify, type PubData, type PubProject } from "@/lib/publishing-types";
import { EmptyState } from "./bits";
import { ImagePlus, Pencil, Sparkles, Trash2, X } from "lucide-react";

interface FormState { name: string; product_name: string; description: string; category: string; product_url: string; tags: string }
const EMPTY: FormState = { name: "", product_name: "", description: "", category: "", product_url: "", tags: "" };

function ProjectForm({ initial, submitLabel, onSubmit, onCancel }: {
  initial: FormState; submitLabel: string; onSubmit: (f: FormState) => Promise<void>; onCancel?: () => void;
}) {
  const [f, setF] = useState<FormState>(initial);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof FormState) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setF((s) => ({ ...s, [k]: e.target.value }));

  return (
    <form className="space-y-3" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      try { await onSubmit(f); if (!onCancel) setF(EMPTY); } finally { setBusy(false); }
    }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1"><Label className="text-xs">Project name *</Label>
          <Input required value={f.name} onChange={set("name")} placeholder="Summer sneaker launch" /></div>
        <div className="space-y-1"><Label className="text-xs">Product name</Label>
          <Input value={f.product_name} onChange={set("product_name")} placeholder="AirRun Sneaker" /></div>
        <div className="space-y-1"><Label className="text-xs">Category</Label>
          <Input value={f.category} onChange={set("category")} placeholder="Footwear" /></div>
        <div className="space-y-1"><Label className="text-xs">Product link</Label>
          <Input value={f.product_url} onChange={set("product_url")} placeholder="https://shop.example.com/airrun" /></div>
      </div>
      <div className="space-y-1"><Label className="text-xs">Description (used as the video description)</Label>
        <Textarea rows={3} value={f.description} onChange={set("description")} /></div>
      <div className="space-y-1"><Label className="text-xs">Tags (comma separated)</Label>
        <Input value={f.tags} onChange={set("tags")} placeholder="sneakers, running, lightweight" /></div>
      <div className="flex gap-2">
        <Button type="submit" size="sm" className="bg-indigo-600 hover:bg-indigo-700" disabled={busy}>{busy ? "Saving…" : submitLabel}</Button>
        {onCancel ? <Button type="button" size="sm" variant="outline" onClick={onCancel}>Cancel</Button> : null}
      </div>
    </form>
  );
}

function ProjectCard({ p, canGenerate, reload, notify, goTo }: {
  p: PubProject; canGenerate: boolean; reload: () => void; notify: Notify; goTo: (tab: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [pending, setPending] = useState<Array<{ file: File; angle: string }>>([]);
  const [uploading, setUploading] = useState(false);
  const [seconds, setSeconds] = useState("3");
  const [aspect, setAspect] = useState("16:9");
  const [generating, setGenerating] = useState(false);

  function pick(files: FileList | null) {
    if (!files) return;
    const next = Array.from(files).map((file, i) => ({ file, angle: ANGLES[(p.image_count + pending.length + i) % ANGLES.length] }));
    setPending((cur) => [...cur, ...next]);
  }

  async function upload() {
    setUploading(true);
    try {
      const fd = new FormData();
      pending.forEach((x) => { fd.append("files", x.file); fd.append("angles", x.angle); });
      await api.postForm(`/publishing/projects/${p.id}/images`, fd);
      setPending([]);
      notify(`${pending.length} image(s) uploaded.`);
      reload();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Image upload failed", "error");
    } finally {
      setUploading(false);
    }
  }

  async function generate() {
    setGenerating(true);
    try {
      await api.post(`/publishing/projects/${p.id}/generate-video`, { seconds_per_image: Number(seconds), aspect });
      notify("Generating your promo video — it appears in the Videos tab in a moment.");
      reload();
      goTo("videos");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Video generation failed", "error");
    } finally {
      setGenerating(false);
    }
  }

  async function removeProject() {
    if (!window.confirm(`Delete project “${p.name}” and its ${p.image_count} image(s)? Videos made from it are kept.`)) return;
    try { await api.delete(`/publishing/projects/${p.id}`); notify("Project deleted."); reload(); }
    catch (err) { notify(err instanceof Error ? err.message : "Delete failed", "error"); }
  }

  async function removeImage(id: string) {
    try { await api.delete(`/publishing/projects/${p.id}/images/${id}`); reload(); }
    catch (err) { notify(err instanceof Error ? err.message : "Delete failed", "error"); }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-2 pb-2">
        <div className="min-w-0">
          <CardTitle className="truncate text-sm">{p.name}</CardTitle>
          <p className="text-xs text-muted-foreground">
            {[p.product_name, p.category].filter(Boolean).join(" · ") || "No product details yet"} · {p.image_count} image(s) · {p.video_count} video(s)
          </p>
        </div>
        <div className="flex gap-1">
          <Button size="sm" variant="outline" onClick={() => setEditing((v) => !v)}><Pencil className="h-3 w-3" /></Button>
          <Button size="sm" variant="outline" className="text-red-700" onClick={removeProject}><Trash2 className="h-3 w-3" /></Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {editing ? (
          <ProjectForm submitLabel="Save changes" onCancel={() => setEditing(false)}
            initial={{ name: p.name, product_name: p.product_name, description: p.description, category: p.category, product_url: p.product_url, tags: p.tags.join(", ") }}
            onSubmit={async (f) => {
              try {
                await api.put(`/publishing/projects/${p.id}`, { ...f, tags: parseTags(f.tags) });
                notify("Project saved."); setEditing(false); reload();
              } catch (err) { notify(err instanceof Error ? err.message : "Save failed", "error"); }
            }} />
        ) : p.description ? <p className="text-xs text-muted-foreground">{p.description}</p> : null}

        {p.images.length > 0 ? (
          <div className="grid grid-cols-3 gap-2 sm:grid-cols-4 lg:grid-cols-6">
            {p.images.map((img) => (
              <div key={img.id} className="group relative overflow-hidden rounded-md border bg-stone-50">
                { }
                <img src={resolveStorageUrl(img.url)} alt={img.angle || img.filename} className="aspect-square w-full object-cover" />
                <span className="absolute bottom-0 left-0 right-0 truncate bg-black/55 px-1 py-0.5 text-[10px] text-white">{img.angle || img.filename}</span>
                <button type="button" aria-label="Remove image" onClick={() => removeImage(img.id)}
                  className="absolute right-1 top-1 hidden rounded bg-white/90 p-0.5 text-red-700 group-hover:block">
                  <X className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        ) : null}

        <div className="rounded-md border border-dashed p-3">
          <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-indigo-700">
            <ImagePlus className="h-4 w-4" /> Add product images (JPG, PNG, WebP — different angles)
            <input type="file" accept="image/jpeg,image/png,image/webp" multiple className="hidden"
              onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
          </label>
          {pending.length > 0 ? (
            <div className="mt-3 space-y-2">
              {pending.map((x, i) => (
                <div key={i} className="flex items-center gap-2 text-xs">
                  <span className="min-w-0 flex-1 truncate">{x.file.name}</span>
                  <Select value={x.angle} onValueChange={(v) => setPending((cur) => cur.map((c, j) => (j === i ? { ...c, angle: v } : c)))}>
                    <SelectTrigger className="h-8 w-32"><SelectValue /></SelectTrigger>
                    <SelectContent>{ANGLES.map((a) => <SelectItem key={a} value={a}>{a}</SelectItem>)}</SelectContent>
                  </Select>
                  <button type="button" aria-label="Remove" onClick={() => setPending((cur) => cur.filter((_, j) => j !== i))}><X className="h-3 w-3" /></button>
                </div>
              ))}
              <Button size="sm" onClick={upload} disabled={uploading} className="bg-indigo-600 hover:bg-indigo-700">
                {uploading ? "Uploading…" : `Upload ${pending.length} image(s)`}
              </Button>
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-end gap-2 rounded-md bg-stone-50 p-3">
          <div className="min-w-0 flex-1 text-xs">
            <p className="font-medium">Auto-generate a promo video from these images</p>
            <p className="text-muted-foreground">
              {canGenerate ? "Builds a cross-fade slideshow. Prefer your own video? Upload it in the Videos tab." : "ffmpeg is not installed on the server — upload a finished video instead."}
            </p>
          </div>
          <Select value={seconds} onValueChange={setSeconds}>
            <SelectTrigger className="h-8 w-28"><SelectValue /></SelectTrigger>
            <SelectContent>{["2", "3", "4", "5", "6"].map((s) => <SelectItem key={s} value={s}>{s}s per image</SelectItem>)}</SelectContent>
          </Select>
          <Select value={aspect} onValueChange={setAspect}>
            <SelectTrigger className="h-8 w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="16:9">16:9 landscape</SelectItem>
              <SelectItem value="9:16">9:16 Shorts</SelectItem>
              <SelectItem value="1:1">1:1 square</SelectItem>
            </SelectContent>
          </Select>
          <Button size="sm" variant="outline" disabled={!canGenerate || p.image_count === 0 || generating} onClick={generate}>
            <Sparkles className="mr-1 h-3 w-3" /> {generating ? "Starting…" : "Generate video"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export function PublishingProjects({ data, reload, notify, goTo }: {
  data: PubData; reload: () => void; notify: Notify; goTo: (tab: string) => void;
}) {
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="pb-2"><CardTitle className="text-sm">New product project</CardTitle></CardHeader>
        <CardContent>
          <ProjectForm initial={EMPTY} submitLabel="Create project" onSubmit={async (f) => {
            try {
              await api.post("/publishing/projects", { ...f, tags: parseTags(f.tags) });
              notify("Project created — now add product images."); reload();
            } catch (err) { notify(err instanceof Error ? err.message : "Could not create the project", "error"); }
          }} />
        </CardContent>
      </Card>

      {data.projects.length === 0
        ? <EmptyState title="No projects yet" hint="A project holds one product's details and its images from different angles." />
        : data.projects.map((p) => (
          <ProjectCard key={p.id} p={p} canGenerate={Boolean(data.overview?.ffmpeg)} reload={reload} notify={notify} goTo={goTo} />
        ))}
    </div>
  );
}
