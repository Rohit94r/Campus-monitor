"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Brand } from "@/components/Shell";
import { Badge, Button, ErrorBox, Field, StatusBadge, inputCls } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { pct } from "@/lib/format";
import type { Camera, RecognizeResult } from "@/lib/types";

const CUSTOM = "__custom__";

export default function CapturePage() {
  const { user, loading, can, logout } = useAuth();
  const router = useRouter();
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [place, setPlace] = useState("");
  const [custom, setCustom] = useState("");
  const [facing, setFacing] = useState<"user" | "environment">("environment");
  const [camOn, setCamOn] = useState(false);
  const [camError, setCamError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RecognizeResult | null>(null);

  useEffect(() => {
    if (!loading && !user) router.replace("/login?next=/capture");
  }, [loading, user, router]);

  useEffect(() => {
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!user) return;
    api<Camera[] | { items: Camera[] }>("/cameras")
      .then((r) => {
        const list = (Array.isArray(r) ? r : r.items).filter((c) => c.active);
        setCameras(list);
        setPlace((p) => p || list[0]?.id || CUSTOM);
      })
      .catch(() => setPlace(CUSTOM));
  }, [user]);

  const stopCamera = useCallback(() => {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    setCamOn(false);
  }, []);
  useEffect(() => stopCamera, [stopCamera]);

  async function startCamera(mode = facing) {
    stopCamera();
    setCamError(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setCamError("Live camera needs HTTPS. Use the photo button below instead.");
      return;
    }
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: mode, width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false });
      streamRef.current = s;
      setCamOn(true);
      requestAnimationFrame(() => {
        if (videoRef.current) {
          videoRef.current.srcObject = s;
          void videoRef.current.play();
        }
      });
    } catch {
      setCamError("Camera permission denied or unavailable. Use the photo button below instead.");
    }
  }

  function setImage(b: Blob) {
    if (preview) URL.revokeObjectURL(preview);
    setBlob(b);
    setPreview(URL.createObjectURL(b));
    setResult(null);
    setError(null);
  }

  function snap() {
    const v = videoRef.current;
    if (!v || !v.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    c.getContext("2d")?.drawImage(v, 0, 0);
    c.toBlob((b) => b && setImage(b), "image/jpeg", 0.9);
    stopCamera();
  }

  async function recognize() {
    if (!blob) return;
    const location = place === CUSTOM ? custom.trim() : "";
    if (place === CUSTOM && !location) {
      setError("Enter a location name or choose a camera.");
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const form = new FormData();
      form.append("image", blob, "capture.jpg");
      form.append("source", "mobile_camera");
      if (place === CUSTOM) form.append("location", location);
      else form.append("camera_id", place);
      setResult(await api<RecognizeResult>("/recognize", { form }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  if (loading || !user) return <p className="p-10 text-center text-sm text-slate-500">Loading...</p>;
  if (!can("operator"))
    return (
      <main className="mx-auto max-w-md p-6 text-sm">
        <p>Operator or admin role is required to capture and recognize.</p>
        <Link className="text-brand-700 underline" href="/">Back to dashboard</Link>
      </main>
    );

  const isUnknown = result && result.status !== "identified";

  return (
    <main className="mx-auto max-w-md space-y-4 p-4">
      <header className="flex items-center justify-between rounded-md bg-brand-900 p-3 text-white">
        <Brand small />
        <div className="flex gap-2 text-xs">
          <Link className="underline" href="/">Dashboard</Link>
          <button className="underline" onClick={async () => { await logout(); router.replace("/login"); }}>Sign out</button>
        </div>
      </header>
      <h1 className="text-lg font-semibold">Mobile capture</h1>
      <p className="text-xs text-slate-600">Only capture people who have consented to recognition. The image is sent over your secure connection and the result is logged as a sighting.</p>

      <Field label="Where are you?">
        <select className={inputCls} value={place} onChange={(e) => setPlace(e.target.value)}>
          {cameras.map((c) => <option key={c.id} value={c.id}>{c.name} - {c.location}</option>)}
          <option value={CUSTOM}>Other location (type below)</option>
        </select>
      </Field>
      {place === CUSTOM && <Field label="Location name"><input className={inputCls} maxLength={200} value={custom} onChange={(e) => setCustom(e.target.value)} placeholder="e.g. Library entrance" /></Field>}

      <div className="overflow-hidden rounded-lg bg-black">
        {camOn ? (
          <video ref={videoRef} playsInline muted className="aspect-[3/4] w-full object-cover" aria-label="Camera preview" />
        ) : preview ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={preview} alt="Captured frame" className="aspect-[3/4] w-full object-cover" />
        ) : (
          <div className="flex aspect-[3/4] items-center justify-center p-6 text-center text-sm text-slate-300">Start the camera or take a photo, then press Recognize.</div>
        )}
      </div>
      <ErrorBox message={camError} />

      <div className="grid grid-cols-2 gap-2">
        {camOn ? (
          <>
            <Button onClick={snap}>Capture frame</Button>
            <Button variant="secondary" onClick={stopCamera}>Stop camera</Button>
          </>
        ) : (
          <>
            <Button onClick={() => startCamera()}>Start live camera</Button>
            <Button variant="secondary" onClick={() => { const n = facing === "user" ? "environment" : "user"; setFacing(n); if (camOn) void startCamera(n); }}>
              Using {facing === "user" ? "front" : "back"} camera
            </Button>
          </>
        )}
      </div>
      <label className="block rounded-md border border-dashed border-slate-300 bg-white p-3 text-center text-sm text-slate-700">
        Or take / choose a photo
        <input type="file" accept="image/*" capture={facing} className="mt-2 block w-full text-xs" onChange={(e) => { const f = e.target.files?.[0]; if (f) { stopCamera(); setImage(f); } }} />
      </label>

      <Button className="w-full" disabled={!blob || busy} onClick={recognize}>{busy ? "Recognizing..." : "Recognize"}</Button>
      <ErrorBox message={error} />

      {result && (
        <section aria-live="polite" className={`rounded-lg border-2 p-4 ${result.status === "identified" ? "border-green-600 bg-green-50" : "border-amber-500 bg-amber-50"}`}>
          <div className="mb-1 flex items-center justify-between"><StatusBadge status={result.status} />{result.deduplicated && <Badge>already logged recently</Badge>}</div>
          {result.status === "identified" && result.person ? (
            <>
              <p className="text-xl font-semibold">{result.person.name}</p>
              <p className="text-sm text-slate-700">{result.person.person_code} - {result.person.role}{result.person.department ? ` - ${result.person.department}` : ""}</p>
            </>
          ) : (
            <p className="text-xl font-semibold">Unknown / Needs review</p>
          )}
          <p className="mt-1 text-sm">Confidence: <strong>{pct(result.confidence)}</strong></p>
          {isUnknown && result.candidates.length > 0 && (
            <p className="mt-1 text-xs text-slate-700">Closest candidate: {result.candidates[0].name} ({pct(result.candidates[0].confidence)}). Not confirmed; sent to the review queue.</p>
          )}
          {(result.faces_detected ?? 1) > 1 && <p className="mt-1 text-xs text-slate-700">{result.faces_detected} faces seen; the largest one was used.</p>}
          <p className="mt-1 text-xs text-slate-600">Logged at {result.location || "selected camera"}.</p>
        </section>
      )}
    </main>
  );
}
