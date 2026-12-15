import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils, type VRM } from "@pixiv/three-vrm";
import type { Settings } from "./api";
import { addAvatarLighting, fitAvatarCamera } from "./avatarPresentation";
import { avatarZoom, type AvatarSignal } from "./avatarBehavior";
import { useAvatarDemo } from "./useAvatarDemo";
import { AvatarMotion, pruneSpringBones } from "./avatarMotion";
import { AvatarMeter } from "./avatarMeter";
import { AvatarMusic } from "./avatarMusic";
import { avatarPointer } from "./avatarPointer";
import { avatarCaption } from "./avatarCaption";
import { AvatarHeadHit } from "./avatarHeadHit";

type Stats = {
  fps: number;
  cpu: number;
  gpu: number | null;
  triangles: number;
  device: string;
};
const cameraKey =
  "wiley-avatar-zoom-" +
  (new URLSearchParams(location.search).get("view") === "avatar"
    ? "desktop"
    : "panel");
// MSAA cost grows with the pixel count. On high-DPI screens render at most
// 1.25x and keep MSAA, instead of 1.5x+MSAA: edges and MToon outlines stay
// smooth for ~30% fewer pixels, and DPR changes need no new WebGL context.
function renderRatio() {
  const ratio = window.devicePixelRatio || 1;
  return ratio >= 1.5 ? 1.25 : ratio;
}
function readZoom() {
  try {
    return avatarZoom(Number(localStorage.getItem(cameraKey) || 1));
  } catch {
    return 1;
  }
}

export function Avatar({
  path,
  signal,
  settings,
  onPlayback,
}: {
  path: string;
  signal: AvatarSignal;
  settings: Settings;
  onPlayback?: (source: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const reportPlayback = useRef(onPlayback);
  reportPlayback.current = onPlayback;
  const [zoom, setZoom] = useState(readZoom);
  const [error, setError] = useState("");
  const [showStats, setShowStats] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  // Bumped to rebuild the renderer when a lost WebGL context never returns.
  const [generation, setGeneration] = useState(0);
  const rebuilds = useRef(0);
  const { demo, setDemo } = useAvatarDemo();
  const [caption, setCaption] = useState({
    name: "В покое",
    text: "Готова помочь",
  });
  const effectiveSignal = demo?.signal || signal;
  const config = useRef({
    signal: effectiveSignal,
    settings,
    zoom,
    demo,
    showStats,
  });
  config.current = { signal: effectiveSignal, settings, zoom, demo, showStats };
  const pointer = useRef({ x: 0, y: 0, yaw: 0 });
  const dragging = useRef<{ x: number; yaw: number } | null>(null);
  const refresh = useRef(() => {});
  function changeZoom(value: number) {
    const next = avatarZoom(value);
    setZoom(next);
    try {
      localStorage.setItem(cameraKey, String(next));
    } catch {
      /* The view still works without persistence. */
    }
  }
  function resetView() {
    pointer.current = { x: 0, y: 0, yaw: 0 };
    changeZoom(1);
    refresh.current();
  }
  useEffect(() => {
    refresh.current();
  }, [
    zoom,
    settings.avatar_fps,
    settings.avatar_motion,
    settings.avatar_gaze,
    settings.avatar_music,
    settings.avatar_expressions,
    Boolean(demo),
  ]);
  useEffect(() => {
    if (!path || !host.current) return;
    const container = host.current;
    let disposed = false,
      contextLost = false,
      failed = false,
      looping = false,
      nativeActive = true,
      receivedActivity = false,
      intersecting = true;
    let frame = 0,
      previous = 0,
      nextFrame = 0,
      elapsed = 0,
      frames = 0,
      sampleFrames = 0,
      cpu = 0,
      sampleStart = 0,
      probed = 0,
      pointerMoved = 0,
      lostTimer = 0;
    let vrm: VRM | undefined,
      motion: AvatarMotion | undefined,
      bounds: THREE.Box3 | undefined,
      head: THREE.Vector3 | undefined,
      headNode: THREE.Object3D | undefined,
      modelHeight = 0;
    let renderer: THREE.WebGLRenderer;
    setError("");
    setStats(null);
    void window.wiley.reportAvatarCapabilities(null).catch(() => {});
    container.dataset.render = "loading";
    try {
      renderer = new THREE.WebGLRenderer({
        alpha: true,
        antialias: true,
        powerPreference: "low-power",
      });
    } catch {
      setError("Не удалось включить 3D. Проверьте драйвер видеокарты.");
      container.dataset.render = "error";
      return;
    }
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping;
    const canvas = renderer.domElement;
    canvas.setAttribute(
      "aria-label",
      "3D-персонаж. Колесо — масштаб, перетаскивание — поворот",
    );
    container.prepend(canvas);
    const musicStatus = container.querySelector<HTMLElement>(
      ".avatar-music-status",
    )!;
    const headRegion = container.querySelector<HTMLElement>(
      ".avatar-head-region",
    )!;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 20);
    addAvatarLighting(scene);
    let meter = new AvatarMeter(renderer.getContext());
    const music = new AvatarMusic();
    let statusText = "";
    let captionKey = "";
    let musicLevel = -1;
    const facePoint = new THREE.Vector3();
    const petHead = new THREE.Vector3();
    let headHit: AvatarHeadHit | undefined;
    const ray = new THREE.Raycaster();
    const mouse = new THREE.Vector2();
    let petUntil = 0;
    let petContext = false;
    const hitHead = (event: MouseEvent) => {
      if (!headHit) return false;
      const box = canvas.getBoundingClientRect();
      if (!box.width || !box.height) return false;
      mouse.set(
        ((event.clientX - box.x) / box.width) * 2 - 1,
        1 - ((event.clientY - box.y) / box.height) * 2,
      );
      ray.setFromCamera(mouse, camera);
      return headHit.contains(ray.ray);
    };
    const pet = (event: MouseEvent) => {
      if (event.button !== 2) return;
      const onHead = hitHead(event);
      const handled = onHead || (event.type === "contextmenu" && petContext);
      if (event.type === "pointerdown") petContext = onHead;
      if (event.type === "contextmenu") petContext = false;
      if (!handled) return;
      event.preventDefault();
      event.stopPropagation();
      if (onHead) petUntil = performance.now() + 2600;
    };
    const stroke = (event: PointerEvent) => {
      if (event.buttons & 2 && hitHead(event))
        petUntil = performance.now() + 1800;
    };
    canvas.addEventListener("pointerdown", pet);
    canvas.addEventListener("pointermove", stroke);
    canvas.addEventListener("contextmenu", pet);
    let watchingPointer = false;
    const watchPointer = (enabled: boolean) => {
      if (enabled === watchingPointer) return;
      watchingPointer = enabled;
      void window.wiley.watchAvatarPointer(enabled).catch(() => {});
    };
    const offPointer = window.wiley.onAvatarPointer((point) => {
      if (!watchingPointer || disposed) return;
      const box = canvas.getBoundingClientRect();
      if (!box.width || !box.height) return;
      if (headNode) headNode.getWorldPosition(facePoint).project(camera);
      else facePoint.set(0, 0.55, 0);
      const target = avatarPointer(
        point,
        {
          x: box.x + ((facePoint.x + 1) * box.width) / 2,
          y: box.y + ((1 - facePoint.y) * box.height) / 2,
        },
        box,
      );
      if (
        Math.abs(target.x - pointer.current.x) > 0.005 ||
        Math.abs(target.y - pointer.current.y) > 0.005
      )
        pointerMoved = performance.now();
      pointer.current.x = target.x;
      pointer.current.y = target.y;
    });
    // One reused options object; the render loop must not allocate per frame.
    const motionOptions = {
      motion: true,
      gaze: true,
      expressions: true,
      strength: 0.65,
      still: undefined as boolean | undefined,
      demo: false,
      pointer: pointer.current,
      yaw: 0,
      music: music.value,
      musicEnabled: true,
      pet: 0,
    };
    const readOptions = (now: number) => {
      const { settings, demo } = config.current;
      motionOptions.motion = demo
        ? !demo.still
        : settings.avatar_motion !== false;
      motionOptions.gaze = !demo && settings.avatar_gaze !== false;
      motionOptions.expressions =
        Boolean(demo) || settings.avatar_expressions !== false;
      motionOptions.strength =
        demo?.strength ?? settings.avatar_expression_strength ?? 0.65;
      motionOptions.still = demo?.still;
      motionOptions.demo = Boolean(demo);
      motionOptions.pointer = pointer.current;
      motionOptions.yaw = pointer.current.yaw;
      motionOptions.music = music.value;
      motionOptions.musicEnabled = settings.avatar_music !== false;
      motionOptions.pet = Math.min(1, Math.max(0, (petUntil - now) / 650));
      return motionOptions;
    };
    const stopLoop = () => {
      looping = false;
      cancelAnimationFrame(frame);
      frame = 0;
      previous = 0;
      nextFrame = 0;
      sampleStart = 0;
      sampleFrames = 0;
      cpu = 0;
      probed = 0;
    };
    const mark = (key: string, value: string) => {
      if (container.dataset[key] !== value) container.dataset[key] = value;
    };
    /**
     * Captions, the music line, the head hit region and the data-* hooks read
     * by the desktop tests change slowly; refresh them at ~10 Hz, not per frame.
     */
    let playbackSource = "";
    const probe = (milliseconds: number) => {
      probed = milliseconds;
      const { signal, settings, demo } = config.current;
      const value = music.value;
      const activeSource = !demo && !value.error && value.active ? value.source : "";
      if (reportPlayback.current && playbackSource !== activeSource) {
        playbackSource = activeSource;
        reportPlayback.current(activeSource);
      }
      const status = demo
        ? "Ручной тест · «Авто» включает реакции на музыку"
        : settings.avatar_motion === false
          ? "Музыка: движения выключены"
          : settings.avatar_music === false
            ? "Музыка: выключено в настройках"
            : value.error ||
              (value.active
                ? `Звук: ${value.source}${signal.phase !== "idle" ? " · пауза на время разговора" : value.bpm ? ` · ≈${value.bpm} уд/мин` : ""}`
                : value.players?.length
                  ? `Ожидаю звук · ${value.players.join(", ")}`
                  : "Ожидаю звук плеера или браузера");
      if (status !== statusText) {
        statusText = status;
        musicStatus.textContent = status;
        musicStatus.setAttribute("title", status);
      }
      const nextCaption =
        motion && motion.petWeight > 0.1
          ? { name: "Поглаживание", text: "Мне приятно, спасибо" }
          : avatarCaption(motion?.pose || "none", signal.emotion, signal.phase);
      const nextKey = nextCaption.name + nextCaption.text;
      if (captionKey !== nextKey) {
        captionKey = nextKey;
        setCaption(nextCaption);
      }
      const expressions = vrm?.expressionManager;
      mark("targetFps", String(settings.avatar_fps || 60));
      mark("dancing", String(Boolean(motion?.pose.startsWith("dance"))));
      mark("musicSource", value.source);
      mark("headYaw", (headNode?.rotation.y || 0).toFixed(3));
      mark("eyeYaw", (vrm?.lookAt?.yaw || 0).toFixed(2));
      mark("pose", motion?.pose || "none");
      mark("petting", String((motion?.petWeight || 0) > 0.1));
      mark("blush", (motion?.blush || 0).toFixed(3));
      mark(
        "skirtLeft",
        (expressions?.getValue("skirtRaiseLeft") || 0).toFixed(3),
      );
      mark(
        "skirtRight",
        (expressions?.getValue("skirtRaiseRight") || 0).toFixed(3),
      );
      mark("smile", (expressions?.getValue("happy") || 0).toFixed(3));
      if (headNode) {
        headNode.getWorldPosition(petHead);
        petHead.y += modelHeight * 0.067;
        facePoint.copy(petHead);
        facePoint.x += modelHeight * 0.072;
        facePoint.project(camera);
        petHead.project(camera);
        const width = canvas.clientWidth,
          height = canvas.clientHeight;
        const x = ((petHead.x + 1) * width) / 2,
          y = ((1 - petHead.y) * height) / 2;
        mark("headX", x.toFixed(1));
        mark("headY", y.toFixed(1));
        const r = (Math.abs(facePoint.x - petHead.x) * width) / 2;
        const left = Math.max(0, x - r),
          top = Math.max(0, y - r * 1.1);
        const style = headRegion.style;
        style.left = left + "px";
        style.top = top + "px";
        style.width = Math.max(0, Math.min(width, x + r) - left) + "px";
        style.height = Math.max(0, Math.min(height, y + r * 1.1) - top) + "px";
      }
      mark("gazeX", pointer.current.x.toFixed(2));
      mark("gazeY", pointer.current.y.toFixed(2));
      mark("energy", (signal.energy || 0).toFixed(2));
      mark("mouth", signal.phase === "speaking" ? "active" : "closed");
    };
    const animate = (milliseconds: number) => {
      if (disposed || !looping) return;
      frame = requestAnimationFrame(animate);
      const { signal, settings, demo, showStats } = config.current;
      // UI/system animation preferences govern the interface. The avatar has
      // explicit motion, gaze, music and FPS controls of its own.
      const fps = settings.avatar_fps || 60;
      // A calm idle loop (breathing, hover, rare wing bursts) looks the same
      // at 30 FPS; anything livelier gets the configured rate.
      const lively =
        Boolean(demo) ||
        !motion ||
        motion.lively ||
        petUntil > milliseconds ||
        dragging.current !== null ||
        milliseconds - pointerMoved < 1200;
      const interval = 1000 / (lively ? fps : Math.min(fps, 30));
      if (milliseconds < nextFrame - 0.5) return;
      // Keep the deadline between refreshes so 30 FPS also works on displays
      // whose refresh rate is not divisible by 30. Never catch up after a stall.
      nextFrame =
        nextFrame && milliseconds - nextFrame < interval
          ? nextFrame + interval
          : milliseconds + interval;
      const delta = previous
        ? Math.min((milliseconds - previous) / 1000, 0.1)
        : 1 / fps;
      previous = milliseconds;
      elapsed += delta;
      if (!sampleStart) sampleStart = milliseconds - delta * 1000;
      const began = performance.now();
      motion?.update(elapsed, delta, signal, readOptions(milliseconds));
      if (music.value.level !== musicLevel) {
        musicLevel = music.value.level;
        container.style.setProperty("--music-level", String(musicLevel));
      }
      if (!probed || milliseconds - probed >= 100) probe(milliseconds);
      if (headNode && bounds && config.current.zoom > 1.5) {
        headNode.getWorldPosition(head!);
        fitAvatarCamera(camera, bounds, config.current.zoom, head);
      }
      if (showStats) meter.begin(milliseconds);
      renderer.render(scene, camera);
      if (showStats) meter.end();
      cpu += performance.now() - began;
      sampleFrames++;
      frames++;
      // Per frame: the desktop tests count real renders through this value.
      container.dataset.renderFrames = String(frames);
      if (milliseconds - sampleStart >= 1000) {
        if (showStats)
          setStats({
            fps: (sampleFrames * 1000) / (milliseconds - sampleStart),
            cpu: cpu / sampleFrames,
            gpu: meter.gpuMs,
            triangles: renderer.info.render.triangles,
            device: meter.device,
          });
        sampleStart = milliseconds;
        cpu = 0;
        sampleFrames = 0;
      }
    };
    let appliedWidth = 0,
      appliedHeight = 0,
      appliedRatio = 0;
    const resize = () => {
      const width = container.clientWidth,
        height = Math.max(
          1,
          container.clientHeight -
            (parseFloat(
              getComputedStyle(container).getPropertyValue("--avatar-footer"),
            ) || 86),
        );
      if (!width || !height || contextLost) return;
      const ratio = renderRatio();
      // Resizing the canvas clears it; skip no-op resizes of a paused view.
      if (
        width !== appliedWidth ||
        height !== appliedHeight ||
        ratio !== appliedRatio
      ) {
        appliedWidth = width;
        appliedHeight = height;
        appliedRatio = ratio;
        renderer.setPixelRatio(ratio);
        renderer.setSize(width, height);
        camera.aspect = width / height;
      }
      if (bounds) fitAvatarCamera(camera, bounds, config.current.zoom, head);
    };
    /**
     * Derive the render state. The loop, the music stream and pointer watching
     * only start or stop when their own state changes: focus changes, resizes
     * and settings refreshes must not reconnect the meter or cancel petting.
     */
    const update = () => {
      if (disposed) return;
      const visible =
        nativeActive &&
        !document.hidden &&
        intersecting &&
        container.clientWidth > 0 &&
        container.clientHeight > 0;
      const state = failed
        ? "error"
        : contextLost
          ? "lost"
          : !vrm
            ? "loading"
            : visible
              ? "running"
              : "paused";
      const running = state === "running";
      mark("render", state);
      if (running && !looping) {
        resize();
        looping = true;
        frame = requestAnimationFrame(animate);
      } else if (!running && looping) stopLoop();
      const { demo, settings } = config.current;
      watchPointer(running && !demo && settings.avatar_gaze !== false);
      music.setEnabled(
        running &&
          !demo &&
          settings.avatar_motion !== false &&
          settings.avatar_music !== false,
      );
    };
    refresh.current = () => {
      resize();
      update();
    };
    const observer = new ResizeObserver(() => {
      resize();
      update();
    });
    observer.observe(container);
    const intersection = new IntersectionObserver(([entry]) => {
      intersecting = entry.isIntersecting;
      update();
    });
    intersection.observe(container);
    // Moving the window to a monitor with another scale changes only the DPR.
    let ratioQuery: MediaQueryList | undefined;
    const ratioChanged = () => {
      ratioQuery?.removeEventListener("change", ratioChanged);
      ratioQuery = window.matchMedia(
        `(resolution: ${window.devicePixelRatio}dppx)`,
      );
      ratioQuery.addEventListener("change", ratioChanged);
      resize();
    };
    ratioChanged();
    const activity = (state: { visible: boolean }) => {
      nativeActive = state.visible;
      update();
    };
    const offActivity = window.wiley.onWindowActivity((state) => {
      receivedActivity = true;
      activity(state);
    });
    void window.wiley
      .windowActivity()
      .then((state) => {
        if (!disposed && !receivedActivity) activity(state);
      })
      .catch(() => {});
    const lost = (event: Event) => {
      event.preventDefault();
      contextLost = true;
      update();
      if (disposed) return;
      setError("Восстанавливаю 3D после сбоя видеодрайвера…");
      clearTimeout(lostTimer);
      lostTimer = window.setTimeout(() => {
        if (disposed || !contextLost) return;
        // The browser did not hand the context back: start over with a new
        // renderer, a bounded number of times.
        if (rebuilds.current < 2) {
          rebuilds.current++;
          setGeneration((value) => value + 1);
        } else
          setError(
            "3D не восстановилось после сбоя видеодрайвера. Перезапустите WileyAI; если ошибка повторится, обновите драйвер видеокарты.",
          );
      }, 5000);
    };
    const restored = () => {
      clearTimeout(lostTimer);
      contextLost = false;
      rebuilds.current = 0;
      appliedWidth = appliedHeight = appliedRatio = 0;
      meter.dispose();
      meter = new AvatarMeter(renderer.getContext());
      if (!disposed) {
        if (!failed) setError("");
        update();
      }
    };
    const wheel = (event: WheelEvent) => {
      if (event.target !== canvas) return;
      event.preventDefault();
      changeZoom(
        config.current.zoom *
          Math.exp(-Math.max(-200, Math.min(200, event.deltaY)) * 0.002),
      );
    };
    container.addEventListener("wheel", wheel, { passive: false });
    canvas.addEventListener("webglcontextlost", lost);
    canvas.addEventListener("webglcontextrestored", restored);
    document.addEventListener("visibilitychange", update);
    resize();
    const manager = new THREE.LoadingManager();
    manager.setURLModifier((url) => {
      if (url.startsWith("blob:") || url.startsWith("data:")) return url;
      throw new Error(
        "Аватар должен содержать встроенные текстуры, без внешних ссылок",
      );
    });
    const loader = new GLTFLoader(manager);
    loader.register((parser) => new VRMLoaderPlugin(parser));
    void window.wiley
      .avatarBytes()
      .then(async (data) => {
        if (disposed) return;
        if (!data)
          throw new Error(
            "Не удалось прочитать файл аватара. Выберите VRM повторно в настройках.",
          );
        // IPC already delivers a private copy; avoid a second ~20 MB one.
        const bytes =
          data.byteOffset === 0 && data.byteLength === data.buffer.byteLength
            ? data.buffer
            : data.buffer.slice(
                data.byteOffset,
                data.byteOffset + data.byteLength,
              );
        const gltf = await loader.parseAsync(bytes as ArrayBuffer, "");
        if (disposed) {
          VRMUtils.deepDispose(gltf.scene);
          return;
        }
        const loaded = gltf.userData.vrm as VRM | undefined;
        if (!loaded) {
          VRMUtils.deepDispose(gltf.scene);
          throw new Error("В файле не найдена совместимая модель VRM");
        }
        vrm = loaded;
        VRMUtils.rotateVRM0(vrm);
        VRMUtils.combineSkeletons(vrm.scene);
        VRMUtils.combineMorphs(vrm);
        // Springs that move no vertex would only cost simulation time.
        pruneSpringBones(vrm);
        scene.add(vrm.scene);
        vrm.scene.updateMatrixWorld(true);
        const height = new THREE.Box3()
          .setFromObject(vrm.scene, true)
          .getSize(new THREE.Vector3()).y;
        motion = new AvatarMotion(vrm, height);
        void window.wiley
          .reportAvatarCapabilities({
            expressions: [
              "happy",
              "sad",
              "angry",
              "surprised",
              "relaxed",
              "aa",
              "ou",
            ].filter(
              (name) =>
                (vrm!.expressionManager?.getExpression(name)?.binds.length ||
                  0) > 0,
            ),
            wings: motion.wingCount,
            gestures: Boolean(
              vrm.humanoid.getNormalizedBoneNode("rightUpperArm") &&
              vrm.humanoid.getNormalizedBoneNode("rightLowerArm"),
            ),
          })
          .catch(() => {});
        vrm.update(0);
        vrm.scene.updateMatrixWorld(true);
        bounds = new THREE.Box3().setFromObject(vrm.scene, true);
        headNode = vrm.humanoid.getNormalizedBoneNode("head") || undefined;
        head = headNode?.getWorldPosition(new THREE.Vector3());
        if (headNode) headHit = new AvatarHeadHit(headNode, height);
        bounds.max.y += height * 0.1;
        modelHeight = bounds.getSize(new THREE.Vector3()).y;
        // Start from the first animated pose and restart hair/cloth springs
        // there, instead of letting them swing in from the bind pose.
        motion.update(
          0,
          0,
          config.current.signal,
          readOptions(performance.now()),
          true,
        );
        vrm.scene.updateMatrixWorld(true);
        vrm.springBoneManager?.setInitState();
        vrm.springBoneManager?.reset();
        container.dataset.ready = "true";
        update();
      })
      .catch((error) => {
        if (!disposed) {
          failed = true;
          update();
          setError(error.message || "Не удалось загрузить VRM");
        }
      });
    return () => {
      disposed = true;
      void window.wiley.reportAvatarCapabilities(null).catch(() => {});
      clearTimeout(lostTimer);
      stopLoop();
      watchPointer(false);
      music.setEnabled(false);
      reportPlayback.current?.("");
      refresh.current = () => {};
      observer.disconnect();
      intersection.disconnect();
      ratioQuery?.removeEventListener("change", ratioChanged);
      offActivity();
      offPointer();
      container.removeEventListener("wheel", wheel);
      canvas.removeEventListener("pointerdown", pet);
      canvas.removeEventListener("pointermove", stroke);
      canvas.removeEventListener("contextmenu", pet);
      canvas.removeEventListener("webglcontextlost", lost);
      canvas.removeEventListener("webglcontextrestored", restored);
      document.removeEventListener("visibilitychange", update);
      meter.dispose();
      if (vrm) VRMUtils.deepDispose(vrm.scene);
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    };
  }, [path, generation]);
  return (
    <div
      className="avatar-stage"
      ref={host}
      data-phase={effectiveSignal.phase}
      data-emotion={
        !demo && settings.avatar_expressions === false
          ? "neutral"
          : effectiveSignal.emotion
      }
      data-testing={Boolean(demo)}
      data-demo={demo?.label || ""}
      data-zoom={zoom.toFixed(2)}
      onPointerDown={(event) => {
        if (!(event.target instanceof HTMLCanvasElement) || event.button !== 0)
          return;
        dragging.current = { x: event.clientX, yaw: pointer.current.yaw };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (dragging.current)
          pointer.current.yaw = THREE.MathUtils.clamp(
            dragging.current.yaw + (event.clientX - dragging.current.x) * 0.005,
            -0.6,
            0.6,
          );
      }}
      onPointerUp={(event) => {
        dragging.current = null;
        if (event.currentTarget.hasPointerCapture(event.pointerId))
          event.currentTarget.releasePointerCapture(event.pointerId);
      }}
      onLostPointerCapture={() => {
        dragging.current = null;
      }}
      onDoubleClick={(event) => {
        if (event.target instanceof HTMLCanvasElement) resetView();
      }}
    >
      <div className="avatar-music-status" aria-label="Состояние музыки" />
      <div
        className="avatar-head-region"
        aria-hidden="true"
        style={{ position: "absolute", pointerEvents: "none" }}
      />
      <div className="avatar-caption" aria-label="Текущая анимация">
        <div>
          <small>{caption.name}</small>
          <span>{caption.text}</span>
        </div>
        {demo && (
          <button
            title="Завершить ручной тест и включить обычные реакции"
            onClick={() => setDemo(null)}
          >
            Авто
          </button>
        )}
      </div>
      {path && (
        <div
          className="avatar-view-controls"
          role="group"
          aria-label="Вид аватара"
        >
          <button
            aria-label="Отдалить аватара"
            title="Отдалить"
            disabled={zoom <= 0.7}
            onClick={() => changeZoom(zoom / 1.15)}
          >
            −
          </button>
          <button
            aria-label="Сбросить вид аватара"
            title="Полный рост · двойной щелчок по модели"
            onClick={resetView}
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            aria-label="Приблизить аватара"
            title="Приблизить"
            disabled={zoom >= 6}
            onClick={() => changeZoom(zoom * 1.15)}
          >
            +
          </button>
          <button
            aria-label="Крупный план лица"
            title="Приблизить лицо"
            onClick={() => changeZoom(4.8)}
          >
            Лицо
          </button>
          <button
            aria-label="Статистика 3D"
            aria-expanded={showStats}
            onClick={() => setShowStats(!showStats)}
          >
            FPS
          </button>
        </div>
      )}
      {showStats && (
        <output
          className="avatar-statistics"
          title={stats?.device || "Измеряю рендер"}
        >
          {stats ? (
            <>
              {stats.fps.toFixed(0)} FPS · предел {settings.avatar_fps || 60}
              <br />
              Кадр JS {stats.cpu.toFixed(1)} мс
              <br />
              GPU{" "}
              {stats.gpu === null
                ? "недоступно"
                : stats.gpu.toFixed(1) + " мс"}{" "}
              · {Math.round(stats.triangles / 1000)} тыс. треугольников
            </>
          ) : (
            "Измеряю рендер…"
          )}
        </output>
      )}
      {error && (
        <div className="avatar-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}
