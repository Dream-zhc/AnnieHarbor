// Annie face: NVIDIA Audio2Face-3D (SDK, MIT) as a small streaming process for face_service.py,
// optionally with Audio2Emotion (the emotion that drives the face comes from the voice itself).
//
// It reads 16 kHz audio on stdin and writes the 52 ARKit weights of every frame on stdout, as soon as
// the model has heard enough audio for that frame. Arguments are key=value:
//   model=<Audio2Face model.json>  tracks=2  fps=30  diffusion=0  identity=0  gpu_solver=0
//   a2e=<Audio2Emotion model.json>  a2e_window=16000  a2e_skip=2  a2e_semantic_blend=0.68
// Binary messages, little endian:
//   stdin   'A' u32 track, u32 n, f32[n]    more audio of the track's reply
//           'E' u32 track                    the reply's audio is complete: send its last frames
//           'R' u32 track                    forget the track's reply (stopped or replaced)
//           'M' u32 track, u32 n, f32[n]    base emotion of the track's next reply (n = emotion size)
//           'Q'                              quit
//   stdout  'H' u32 len, json               loaded: weight count, fps, sample rate, tracks, emotions
//           'F' u32 track, i64 ts, u32 n, f32[n]   one frame; ts is its 16 kHz sample
//           'S' u32 track, i64 ts, u32 n, f32[n]   the emotion Audio2Emotion heard (about 5 a second)
//           'K' u32 track                    done with the command (after its frames)
//           'D' u32 track, u64 frames       every frame of the completed reply is out (ends 'E')
//           'X' u32 len, utf8               an error; the process exits after a fatal one
#include "audio2emotion/audio2emotion.h"
#include "audio2face/audio2face.h"
#include "audio2x/cuda_utils.h"

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <map>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <unistd.h>
#endif

namespace {

struct Destroyer {
  template <typename T> void operator()(T* p) const { if (p) p->Destroy(); }
};
template <typename T> using Owned = std::unique_ptr<T, Destroyer>;

std::mutex out;  // the solver calls back from its own threads
std::FILE* proto = nullptr;  // the real stdout; fd 1 itself goes to stderr so no library print can mix in

void put(const void* data, std::size_t size) { std::fwrite(data, 1, size, proto); }

void sendText(char type, const std::string& text) {
  std::lock_guard<std::mutex> lock(out);
  const auto size = static_cast<std::uint32_t>(text.size());
  std::fputc(type, proto);
  put(&size, 4);
  put(text.data(), size);
  std::fflush(proto);
}

void sendAck(char type, std::uint32_t track) {
  std::lock_guard<std::mutex> lock(out);
  std::fputc(type, proto);
  put(&track, 4);
  std::fflush(proto);
}

void sendValues(char type, std::uint32_t track, std::int64_t timestamp, const float* values, std::uint32_t count) {
  std::lock_guard<std::mutex> lock(out);
  std::fputc(type, proto);
  put(&track, 4);
  put(&timestamp, 8);
  put(&count, 4);
  put(values, count * sizeof(float));
  std::fflush(proto);
}

bool take(void* data, std::size_t size) { return std::fread(data, 1, size, stdin) == size; }

struct Bridge {
  Owned<nva2f::IBlendshapeExecutorBundle> bundle;
  Owned<nva2e::IEmotionExecutor> emotion;  // Audio2Emotion, when enabled
  std::int64_t emotionShift = 0;  // an emotion is placed where the face may use it without waiting
  float semanticBlend = 0.68f;  // weight of cloud semantic emotion when non-zero (fused with A2E)
  std::vector<std::vector<float>> emotions;  // cloud/base emotion per track
  std::vector<std::atomic<std::uint64_t>> frames;
  std::vector<std::int64_t> lastEmotion, lastReport;
  std::vector<float> scratch, fused;
  explicit Bridge(std::size_t tracks)
      : emotions(tracks), frames(tracks), lastEmotion(tracks, -1), lastReport(tracks, -1) {}
};

void onFrame(void* user, const nva2f::IBlendshapeExecutor::HostResults& results, std::error_code error) {
  auto& bridge = *static_cast<Bridge*>(user);
  if (error) {
    sendText('X', "frame: " + error.message());
    return;
  }
  const auto track = static_cast<std::uint32_t>(results.trackIndex);
  sendValues('F', track, results.timeStampCurrentFrame, results.weights.Data(),
             static_cast<std::uint32_t>(results.weights.Size()));
  bridge.frames[track]++;
}

// Audio2Emotion's window is centred on its timestamp; it is moved later by `emotionShift` so that the
// face never waits for it longer than for its own 0.26 s of look-ahead. When a non-zero cloud semantic
// emotion was set via 'M', fuse it with A2E so semantics guide the upper face while acoustics keep vitality.
bool onEmotion(void* user, const nva2e::IEmotionExecutor::Results& results) {
  auto& bridge = *static_cast<Bridge*>(user);
  const auto track = results.trackIndex;
  const std::int64_t timestamp = results.timeStampCurrentFrame + bridge.emotionShift;
  auto& accumulator = bridge.bundle->GetEmotionAccumulator(track);
  if (timestamp <= bridge.lastEmotion[track] || accumulator.IsClosed()) return true;
  const auto& semantic = bridge.emotions[track];
  const bool hasSemantic = bridge.semanticBlend > 0.0f && semantic.size() == results.emotions.Size() &&
      std::any_of(semantic.begin(), semantic.end(), [](float v) { return v > 1e-4f; });
  const bool report = timestamp - bridge.lastReport[track] >= 3200;
  if (hasSemantic || report) {
    bridge.scratch.resize(results.emotions.Size());
    nva2x::CopyDeviceToHost(nva2x::HostTensorFloatView{bridge.scratch.data(), bridge.scratch.size()},
                            results.emotions, results.cudaStream);
    bridge.bundle->GetCudaStream().Synchronize();
  }
  if (hasSemantic) {
    const float w = std::clamp(bridge.semanticBlend, 0.0f, 1.0f);
    // Emotion order: 0=amazement, 1=anger, 2=cheekiness, 3=disgust, 4=fear, 5=grief, 6=joy, 7=outofbreath, 8=pain, 9=sadness
    const bool positive = semantic.size() > 9 && (semantic[6] >= 0.25f || semantic[2] >= 0.25f || semantic[0] >= 0.25f) &&
        semantic[1] < 0.05f && semantic[3] < 0.05f && semantic[9] < 0.15f;
    const bool angry = semantic.size() > 9 && (semantic[1] >= 0.35f || semantic[3] >= 0.35f);
    const bool sad = semantic.size() > 9 && (semantic[9] >= 0.35f || semantic[5] >= 0.20f) && semantic[1] < 0.20f;
    bridge.fused.resize(semantic.size());
    for (std::size_t i = 0; i < semantic.size(); ++i) {
      float acoustic = bridge.scratch[i];
      if (positive && (i == 1 || i == 3 || i == 9)) acoustic *= 0.10f;
      else if (angry && (i == 6 || i == 2)) acoustic *= 0.10f;
      else if (sad && (i == 6 || i == 1 || i == 3)) acoustic *= 0.15f;
      bridge.fused[i] = std::clamp(w * semantic[i] + (1.0f - w) * acoustic, 0.0f, 1.0f);
    }
    const nva2x::HostTensorFloatConstView view{bridge.fused.data(), bridge.fused.size()};
    if (auto error = accumulator.Accumulate(timestamp, view, results.cudaStream)) {
      sendText('X', "emotion: " + error.message());
      return false;
    }
  } else {
    if (auto error = accumulator.Accumulate(timestamp, results.emotions, results.cudaStream)) {
      sendText('X', "emotion: " + error.message());
      return false;
    }
  }
  bridge.lastEmotion[track] = timestamp;
  if (report) {
    const auto& outVals = hasSemantic ? bridge.fused : bridge.scratch;
    sendValues('S', static_cast<std::uint32_t>(track), timestamp, outVals.data(),
               static_cast<std::uint32_t>(outVals.size()));
    bridge.lastReport[track] = timestamp;
  }
  return true;
}

std::error_code reset(Bridge& bridge, std::size_t track) {
  auto& bundle = *bridge.bundle;
  if (auto error = bundle.GetExecutor().Wait(track)) return error;
  if (auto error = bundle.GetExecutor().Reset(track)) return error;
  if (bridge.emotion) {
    if (auto error = bridge.emotion->Reset(track)) return error;
  }
  if (auto error = bundle.GetAudioAccumulator(track).Reset()) return error;
  auto& emotion = bundle.GetEmotionAccumulator(track);
  if (auto error = emotion.Reset()) return error;
  const auto& values = bridge.emotions[track];
  const nva2x::HostTensorFloatConstView base{values.data(), values.size()};
  if (auto error = emotion.Accumulate(0, base, bundle.GetCudaStream().Data())) return error;
  bridge.frames[track] = 0;
  bridge.lastEmotion[track] = 0;
  bridge.lastReport[track] = -1;
  if (!bridge.emotion) return emotion.Close();
  // Until Audio2Emotion's first window is in, the face uses the base emotion.
  if (bridge.emotionShift > 1) {
    if (auto error = emotion.Accumulate(bridge.emotionShift - 1, base, bundle.GetCudaStream().Data()))
      return error;
    bridge.lastEmotion[track] = bridge.emotionShift - 1;
  }
  return {};
}

std::error_code run(Bridge& bridge) {
  auto& executor = bridge.bundle->GetExecutor();
  for (bool progressed = true; progressed;) {
    progressed = false;
    if (bridge.emotion) {
      while (nva2x::GetNbReadyTracks(*bridge.emotion) > 0) {
        if (auto error = bridge.emotion->Execute(nullptr)) return error;
        progressed = true;
      }
      for (std::size_t track = 0; track < executor.GetNbTracks(); ++track) {
        auto& emotion = bridge.bundle->GetEmotionAccumulator(track);
        if (bridge.bundle->GetAudioAccumulator(track).IsClosed() && !emotion.IsClosed() &&
            bridge.emotion->GetNbAvailableExecutions(track) == 0) {
          if (auto error = emotion.Close()) return error;
          progressed = true;
        }
      }
    }
    while (nva2x::GetNbReadyTracks(executor) > 0) {
      if (auto error = executor.Execute(nullptr)) return error;
      progressed = true;
    }
  }
  for (std::size_t track = 0; track < executor.GetNbTracks(); ++track) {
    if (auto error = executor.Wait(track)) return error;
  }
  return {};
}

int fail(const std::string& what, std::error_code error = {}) {
  sendText('X', error ? what + ": " + error.message() : what);
  return 1;
}

}  // namespace

int main(int argc, char** argv) {
#ifdef _WIN32
  _setmode(_fileno(stdin), _O_BINARY);
  _setmode(_fileno(stdout), _O_BINARY);
  std::fflush(stdout);
  proto = _fdopen(_dup(_fileno(stdout)), "wb");
  _dup2(_fileno(stderr), _fileno(stdout));
#else
  std::fflush(stdout);
  proto = fdopen(dup(fileno(stdout)), "wb");
  dup2(fileno(stderr), fileno(stdout));
#endif
  if (!proto) return 1;
  std::map<std::string, std::string> args;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    const auto equal = arg.find('=');
    if (equal == std::string::npos) return fail("arguments are key=value: " + arg);
    args[arg.substr(0, equal)] = arg.substr(equal + 1);
  }
  const auto get = [&](const char* key, const char* fallback) {
    const auto found = args.find(key);
    return found == args.end() ? std::string(fallback) : found->second;
  };
  const std::string model = get("model", "");
  if (model.empty()) return fail("usage: a2f-bridge model=<model.json> [tracks=2] [fps=30] [a2e=<model.json>]");
  const std::size_t tracks = std::stoul(get("tracks", "2"));
  const std::size_t fps = std::stoul(get("fps", "30"));
  const bool diffusion = get("diffusion", "0") == "1";
  const std::size_t identity = std::stoul(get("identity", "0"));
  const bool gpuSolver = get("gpu_solver", "0") == "1";
  const std::string a2e = get("a2e", "");
  const std::size_t a2eWindow = std::stoul(get("a2e_window", "16000"));
  const std::size_t a2eSkip = std::stoul(get("a2e_skip", "2"));
  const float a2eSemanticBlend = std::clamp(std::stof(get("a2e_semantic_blend", "0.68")), 0.0f, 1.0f);
  if (tracks < 1 || tracks > 8) return fail("tracks must be 1..8");

  if (auto error = nva2x::SetCudaDeviceIfNeeded(0)) return fail("cuda", error);
  Bridge bridge(tracks);
  bridge.semanticBlend = a2eSemanticBlend;
  const auto skin = nva2f::IGeometryExecutor::ExecutionOption::Skin;
  bridge.bundle.reset(diffusion
      ? nva2f::ReadDiffusionBlendshapeSolveExecutorBundle(tracks, model.c_str(), skin, gpuSolver, identity,
                                                          true, nullptr, nullptr)
      : nva2f::ReadRegressionBlendshapeSolveExecutorBundle(tracks, model.c_str(), skin, gpuSolver, fps, 1,
                                                           nullptr, nullptr));
  if (!bridge.bundle) return fail("cannot load " + model);
  auto& executor = bridge.bundle->GetExecutor();
  if (executor.GetResultType() != nva2f::IBlendshapeExecutor::ResultsType::HOST)
    return fail("the blendshape solver does not return host results");
  if (auto error = executor.SetResultsCallback(onFrame, &bridge)) return fail("callback", error);
  const auto emotionSize = bridge.bundle->GetEmotionAccumulator(0).GetEmotionSize();

  if (!a2e.empty()) {
    const auto info = Owned<nva2e::IClassifierModel::IEmotionModelInfo>(nva2e::ReadClassifierModelInfo(a2e.c_str()));
    if (!info) return fail("cannot load " + a2e);
    std::vector<const nva2x::IAudioAccumulator*> audio(tracks);
    for (std::size_t track = 0; track < tracks; ++track) audio[track] = &bridge.bundle->GetAudioAccumulator(track);
    nva2e::EmotionExecutorCreationParameters params;
    params.cudaStream = bridge.bundle->GetCudaStream().Data();
    params.nbTracks = tracks;
    params.sharedAudioAccumulators = audio.data();
    const auto classifier = info->GetExecutorCreationParameters(a2eWindow, fps, 1, a2eSkip);
    bridge.emotion.reset(nva2e::CreateClassifierEmotionExecutor(params, classifier));
    if (!bridge.emotion) return fail("cannot create the Audio2Emotion executor");
    if (bridge.emotion->GetEmotionsSize() != emotionSize) return fail("Audio2Emotion and Audio2Face emotion sizes differ");
    if (auto error = bridge.emotion->SetResultsCallback(onEmotion, &bridge)) return fail("emotion callback", error);
    // The emotion of a window centred on t needs the audio up to t + window/2; Audio2Face needs t + 4160.
    bridge.emotionShift = std::max<std::int64_t>(0, static_cast<std::int64_t>(a2eWindow / 2) - 4160);
  }
  for (std::size_t track = 0; track < tracks; ++track) {
    bridge.emotions[track].assign(emotionSize, 0.0f);
    if (auto error = reset(bridge, track)) return fail("reset", error);
  }
  std::size_t numerator = fps, denominator = 1;
  executor.GetFrameRate(numerator, denominator);
  std::ostringstream header;
  header << "{\"weights\":" << executor.GetWeightCount() << ",\"fps_num\":" << numerator
         << ",\"fps_den\":" << denominator << ",\"sample_rate\":" << executor.GetSamplingRate()
         << ",\"tracks\":" << tracks << ",\"emotion_size\":" << emotionSize
         << ",\"diffusion\":" << (diffusion ? "true" : "false")
         << ",\"a2e\":" << (bridge.emotion ? "true" : "false")
         << ",\"a2e_shift\":" << bridge.emotionShift
         << ",\"semantic_blend\":" << bridge.semanticBlend << "}";
  sendText('H', header.str());

  std::vector<float> buffer;
  for (;;) {
    const int command = std::fgetc(stdin);
    if (command == EOF || command == 'Q') break;
    std::uint32_t track = 0;
    if (!take(&track, 4) || track >= tracks) return fail("bad track");
    std::error_code error;
    if (command == 'A' || command == 'M') {
      std::uint32_t count = 0;
      if (!take(&count, 4) || count > 16000 * 60) return fail("bad size");
      buffer.resize(count);
      if (count && !take(buffer.data(), count * sizeof(float))) return fail("short read");
      if (command == 'M') {
        if (count != emotionSize) return fail("bad emotion size");
        bridge.emotions[track] = buffer;
      } else {
        auto& audio = bridge.bundle->GetAudioAccumulator(track);
        if (!audio.IsClosed() && count > 0) {
          error = audio.Accumulate(nva2x::HostTensorFloatConstView{buffer.data(), buffer.size()},
                                   bridge.bundle->GetCudaStream().Data());
          if (!error) error = run(bridge);
        }
      }
      if (!error) sendAck('K', track);
    } else if (command == 'E') {
      auto& audio = bridge.bundle->GetAudioAccumulator(track);
      if (!audio.IsClosed()) error = audio.Close();
      if (!error) error = run(bridge);
      if (!error) {
        const std::uint64_t count = bridge.frames[track];
        std::lock_guard<std::mutex> lock(out);
        std::fputc('D', proto);
        put(&track, 4);
        put(&count, 8);
        std::fflush(proto);
      }
    } else if (command == 'R') {
      error = reset(bridge, track);
      if (!error) sendAck('K', track);
    } else {
      return fail("bad command");
    }
    if (error) return fail("track " + std::to_string(track), error);
  }
  for (std::size_t track = 0; track < tracks; ++track) executor.Wait(track);
  return 0;
}
