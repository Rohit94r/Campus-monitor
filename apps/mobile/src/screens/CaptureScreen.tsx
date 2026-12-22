import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as ImagePicker from "expo-image-picker";
import { Button, ErrorBanner, colors } from "../components/ui";
import { ApiError, listCameras, recognize } from "../lib/api";
import type { Camera, RecognizeResult } from "../lib/types";
import { getItem, setItem, KEYS } from "../lib/storage";

interface Props {
  baseUrl: string;
  token: string;
  onResult: (result: RecognizeResult, placeLabel: string, photoUri: string) => void;
  onAuthError: () => void;
}

const CUSTOM = "__custom__";

export default function CaptureScreen({ baseUrl, token, onResult, onAuthError }: Props) {
  const [permission, requestPermission] = useCameraPermissions();
  const camRef = useRef<CameraView>(null);
  const [facing, setFacing] = useState<"front" | "back">("back");
  const [ready, setReady] = useState(false);
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [placeId, setPlaceId] = useState<string>(CUSTOM);
  const [customLocation, setCustomLocation] = useState("");
  const [loadingCams, setLoadingCams] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handle = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.code === "UNAUTHENTICATED") onAuthError();
      setError(e instanceof ApiError ? e.message : "Something went wrong. Please try again.");
    },
    [onAuthError],
  );

  useEffect(() => {
    (async () => {
      try {
        const [list, saved] = await Promise.all([listCameras(baseUrl, token), getItem(KEYS.placeId)]);
        setCameras(list);
        if (saved && list.some((c) => c.id === saved)) setPlaceId(saved);
        else if (list.length) setPlaceId(list[0].id);
      } catch (e) {
        handle(e);
      } finally {
        setLoadingCams(false);
      }
    })();
  }, [baseUrl, token, handle]);

  const selectPlace = (id: string) => {
    setPlaceId(id);
    if (id !== CUSTOM) void setItem(KEYS.placeId, id);
  };

  const place = () => {
    if (placeId === CUSTOM) {
      const loc = customLocation.trim();
      return loc ? { label: loc, p: { location: loc } } : null;
    }
    const c = cameras.find((x) => x.id === placeId);
    return c ? { label: `${c.name} - ${c.location}`, p: { cameraId: c.id } } : null;
  };

  const submit = async (uri: string) => {
    const pl = place();
    if (!pl) {
      setError("Choose a camera/location (or type a location) first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await recognize(baseUrl, token, uri, pl.p);
      onResult(result, pl.label, uri);
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  };

  const takePhoto = async () => {
    if (!camRef.current || !ready || busy) return;
    try {
      const photo = await camRef.current.takePictureAsync({ quality: 0.8, skipProcessing: false });
      await submit(photo.uri);
    } catch {
      setError("Could not capture a photo. Try again.");
    }
  };

  const pickPhoto = async () => {
    const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!perm.granted) {
      setError("Photo library permission was denied. Enable it in system settings.");
      return;
    }
    const res = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ["images"], quality: 0.85 });
    if (!res.canceled && res.assets[0]) await submit(res.assets[0].uri);
  };

  return (
    <ScrollView contentContainerStyle={st.wrap}>
      <Text style={st.h1}>Capture</Text>
      <Text style={st.label}>Camera / location</Text>
      {loadingCams ? (
        <ActivityIndicator />
      ) : (
        <View style={st.chips}>
          {cameras.map((c) => (
            <Pressable key={c.id} onPress={() => selectPlace(c.id)} style={[st.chip, placeId === c.id && st.chipOn]}>
              <Text style={[st.chipText, placeId === c.id && st.chipTextOn]}>
                {c.name} - {c.location}
              </Text>
            </Pressable>
          ))}
          <Pressable onPress={() => selectPlace(CUSTOM)} style={[st.chip, placeId === CUSTOM && st.chipOn]}>
            <Text style={[st.chipText, placeId === CUSTOM && st.chipTextOn]}>Other location...</Text>
          </Pressable>
        </View>
      )}
      {placeId === CUSTOM ? (
        <TextInput
          style={st.input}
          value={customLocation}
          onChangeText={setCustomLocation}
          placeholder="e.g. Library entrance"
          maxLength={200}
        />
      ) : null}

      {!permission ? (
        <ActivityIndicator />
      ) : !permission.granted ? (
        <View style={st.card}>
          <Text style={{ marginBottom: 8 }}>
            Camera access is needed to capture a photo of a consenting person. You can also pick a photo from the library.
          </Text>
          <Button
            title={permission.canAskAgain ? "Allow camera" : "Camera blocked - enable in system settings"}
            onPress={() => void requestPermission()}
            disabled={!permission.canAskAgain}
          />
        </View>
      ) : (
        <View style={st.cameraBox}>
          <CameraView ref={camRef} style={st.camera} facing={facing} onCameraReady={() => setReady(true)} />
          {busy ? (
            <View style={st.overlay}>
              <ActivityIndicator color="#fff" size="large" />
              <Text style={{ color: "#fff", marginTop: 8 }}>Recognizing...</Text>
            </View>
          ) : null}
        </View>
      )}
      <ErrorBanner message={error} />
      <View style={{ gap: 10 }}>
        {permission?.granted ? (
          <>
            <Button title="Take photo and recognize" onPress={takePhoto} disabled={!ready} loading={busy} />
            <Button title={`Switch to ${facing === "back" ? "front" : "back"} camera`} variant="secondary" onPress={() => setFacing(facing === "back" ? "front" : "back")} />
          </>
        ) : null}
        <Button title="Pick from library" variant="secondary" onPress={pickPhoto} disabled={busy} />
      </View>
      <Text style={st.note}>Only photograph people who have consented and are enrolled. Photos are sent over the network to the college server.</Text>
    </ScrollView>
  );
}

const st = StyleSheet.create({
  wrap: { padding: 16, gap: 10 },
  h1: { fontSize: 22, fontWeight: "700", color: colors.text },
  label: { color: colors.muted },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: { borderWidth: 1, borderColor: colors.border, backgroundColor: "#fff", borderRadius: 999, paddingVertical: 8, paddingHorizontal: 12 },
  chipOn: { backgroundColor: colors.primary, borderColor: colors.primary },
  chipText: { color: colors.text },
  chipTextOn: { color: "#fff" },
  input: { backgroundColor: "#fff", borderWidth: 1, borderColor: colors.border, borderRadius: 8, padding: 12, fontSize: 16 },
  card: { backgroundColor: colors.card, padding: 14, borderRadius: 10, borderWidth: 1, borderColor: colors.border },
  cameraBox: { borderRadius: 12, overflow: "hidden", backgroundColor: "#000" },
  camera: { width: "100%", aspectRatio: 3 / 4 },
  overlay: { ...StyleSheet.absoluteFill, backgroundColor: "rgba(0,0,0,0.55)", alignItems: "center", justifyContent: "center" },
  note: { color: colors.muted, fontSize: 12 },
});
