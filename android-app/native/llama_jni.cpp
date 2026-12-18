#include <jni.h>
#include <android/log.h>
#include <llama.h>

#include <algorithm>
#include <cstdint>
#include <exception>
#include <mutex>
#include <string>
#include <vector>

#define LOG_TAG "MA-RL-LocalAI"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

struct LocalModel {
    llama_model * model = nullptr;
    llama_context * context = nullptr;
    std::mutex mutex;
};

static std::once_flag g_backend_once;

static std::string jstring_to_utf8(JNIEnv * env, jstring value) {
    if (value == nullptr) return {};
    const jsize length = env->GetStringLength(value);
    const jchar * chars = env->GetStringChars(value, nullptr);
    if (chars == nullptr) return {};
    std::string result;
    result.reserve(static_cast<size_t>(length) * 3);
    for (jsize i = 0; i < length; ++i) {
        uint32_t cp = chars[i];
        if (cp >= 0xD800 && cp <= 0xDBFF && i + 1 < length) {
            const uint32_t low = chars[i + 1];
            if (low >= 0xDC00 && low <= 0xDFFF) {
                cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                ++i;
            }
        }
        if (cp <= 0x7F) {
            result.push_back(static_cast<char>(cp));
        } else if (cp <= 0x7FF) {
            result.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            result.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp <= 0xFFFF) {
            result.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            result.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            result.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            result.push_back(static_cast<char>(0xF0 | (cp >> 18)));
            result.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            result.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            result.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
    }
    env->ReleaseStringChars(value, chars);
    return result;
}

static jstring utf8_to_jstring(JNIEnv * env, const std::string & value) {
    std::vector<jchar> utf16;
    utf16.reserve(value.size());
    size_t i = 0;
    while (i < value.size()) {
        const uint8_t a = static_cast<uint8_t>(value[i]);
        uint32_t cp = 0xFFFD;
        size_t count = 1;
        if (a < 0x80) {
            cp = a;
        } else if ((a & 0xE0) == 0xC0 && i + 1 < value.size()) {
            cp = ((a & 0x1F) << 6) | (static_cast<uint8_t>(value[i + 1]) & 0x3F);
            count = 2;
        } else if ((a & 0xF0) == 0xE0 && i + 2 < value.size()) {
            cp = ((a & 0x0F) << 12) | ((static_cast<uint8_t>(value[i + 1]) & 0x3F) << 6) |
                    (static_cast<uint8_t>(value[i + 2]) & 0x3F);
            count = 3;
        } else if ((a & 0xF8) == 0xF0 && i + 3 < value.size()) {
            cp = ((a & 0x07) << 18) | ((static_cast<uint8_t>(value[i + 1]) & 0x3F) << 12) |
                    ((static_cast<uint8_t>(value[i + 2]) & 0x3F) << 6) |
                    (static_cast<uint8_t>(value[i + 3]) & 0x3F);
            count = 4;
        }
        i += count;
        if (cp <= 0xFFFF) {
            utf16.push_back(static_cast<jchar>(cp));
        } else if (cp <= 0x10FFFF) {
            cp -= 0x10000;
            utf16.push_back(static_cast<jchar>(0xD800 + (cp >> 10)));
            utf16.push_back(static_cast<jchar>(0xDC00 + (cp & 0x3FF)));
        } else {
            utf16.push_back(static_cast<jchar>(0xFFFD));
        }
    }
    return env->NewString(utf16.data(), static_cast<jsize>(utf16.size()));
}

static void throw_java(JNIEnv * env, const char * message) {
    jclass cls = env->FindClass("java/lang/IllegalStateException");
    if (cls != nullptr) env->ThrowNew(cls, message);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_agentcodebase_app_MainActivity_nativeCreateModel(JNIEnv * env, jclass, jstring jpath, jint threads) {
    const std::string path = jstring_to_utf8(env, jpath);
    if (path.empty()) {
        throw_java(env, "Model path is empty.");
        return 0;
    }
    try {
        std::call_once(g_backend_once, [] { llama_backend_init(); });
        auto * handle = new LocalModel();
        llama_model_params model_params = llama_model_default_params();
        model_params.use_mmap = true;
        model_params.use_mlock = false;
        handle->model = llama_load_model_from_file(path.c_str(), model_params);
        if (handle->model == nullptr) {
            delete handle;
            throw_java(env, "Could not open the bundled GGUF model. Check storage and reinstall the APK if the file is incomplete.");
            return 0;
        }

        llama_context_params context_params = llama_context_default_params();
        context_params.n_ctx = 2048;
        context_params.n_batch = 2048;
        context_params.n_ubatch = 512;
        context_params.n_seq_max = 1;
        context_params.n_threads = std::max(1, static_cast<int>(threads));
        context_params.n_threads_batch = std::max(1, static_cast<int>(threads));
        handle->context = llama_new_context_with_model(handle->model, context_params);
        if (handle->context == nullptr) {
            llama_free_model(handle->model);
            delete handle;
            throw_java(env, "Not enough memory to initialize the local model. Close other apps and try again.");
            return 0;
        }
        LOGI("TinyLlama loaded from %s using %d threads", path.c_str(), context_params.n_threads);
        return reinterpret_cast<jlong>(handle);
    } catch (const std::exception & error) {
        LOGE("Model load failed: %s", error.what());
        throw_java(env, error.what());
    } catch (...) {
        throw_java(env, "Unexpected error while loading the local model.");
    }
    return 0;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_agentcodebase_app_MainActivity_nativeGenerate(JNIEnv * env, jclass, jlong pointer, jstring jprompt, jint max_tokens) {
    auto * handle = reinterpret_cast<LocalModel *>(pointer);
    if (handle == nullptr || handle->model == nullptr || handle->context == nullptr) {
        throw_java(env, "The local model is not loaded.");
        return nullptr;
    }
    try {
        const std::string prompt = jstring_to_utf8(env, jprompt);
        if (prompt.empty()) {
            throw_java(env, "Enter a prompt first.");
            return nullptr;
        }
        std::lock_guard<std::mutex> guard(handle->mutex);
        llama_kv_cache_clear(handle->context);
        std::vector<llama_token> tokens(prompt.size() + 8);
        int32_t token_count = llama_tokenize(handle->model, prompt.c_str(), static_cast<int32_t>(prompt.size()),
                tokens.data(), static_cast<int32_t>(tokens.size()), true, true);
        if (token_count < 0) {
            tokens.resize(static_cast<size_t>(-token_count));
            token_count = llama_tokenize(handle->model, prompt.c_str(), static_cast<int32_t>(prompt.size()),
                    tokens.data(), static_cast<int32_t>(tokens.size()), true, true);
        }
        if (token_count <= 0) {
            throw_java(env, "Could not tokenize the prompt.");
            return nullptr;
        }
        tokens.resize(static_cast<size_t>(token_count));

        // The Java prompt builder budgets complete sections against this limit.
        constexpr int32_t prompt_limit = 1792;
        if (token_count > prompt_limit) {
            throw_java(env, "The local prompt exceeds its context budget. Shorten the question and try again.");
            return nullptr;
        }

        llama_batch batch = llama_batch_get_one(tokens.data(), token_count);
        if (llama_decode(handle->context, batch) != 0) {
            throw_java(env, "The phone could not evaluate this prompt. Try a shorter message.");
            return nullptr;
        }
        llama_sampler_chain_params sampler_params = llama_sampler_chain_default_params();
        llama_sampler * sampler = llama_sampler_chain_init(sampler_params);
        llama_sampler_chain_add(sampler, llama_sampler_init_top_k(40));
        llama_sampler_chain_add(sampler, llama_sampler_init_top_p(0.9f, 1));
        llama_sampler_chain_add(sampler, llama_sampler_init_temp(0.7f));
        llama_sampler_chain_add(sampler, llama_sampler_init_dist(static_cast<uint32_t>(llama_time_us())));

        std::string output;
        const int32_t limit = std::max(1, std::min(256, static_cast<int>(max_tokens)));
        for (int32_t i = 0; i < limit; ++i) {
            const llama_token token = llama_sampler_sample(sampler, handle->context, -1);
            llama_sampler_accept(sampler, token);
            if (llama_token_is_eog(handle->model, token)) break;

            char piece[256];
            int32_t piece_size = llama_token_to_piece(handle->model, token, piece, sizeof(piece), 0, false);
            if (piece_size < 0) {
                std::vector<char> dynamic_piece(static_cast<size_t>(-piece_size));
                piece_size = llama_token_to_piece(handle->model, token, dynamic_piece.data(),
                        static_cast<int32_t>(dynamic_piece.size()), 0, false);
                if (piece_size > 0) output.append(dynamic_piece.data(), static_cast<size_t>(piece_size));
            } else if (piece_size > 0) {
                output.append(piece, static_cast<size_t>(piece_size));
            }

            if (i + 1 < limit) {
                llama_token next_token = token;
                batch = llama_batch_get_one(&next_token, 1);
                if (llama_decode(handle->context, batch) != 0) break;
            }
        }
        llama_sampler_free(sampler);
        return utf8_to_jstring(env, output);
    } catch (const std::exception & error) {
        LOGE("Generation failed: %s", error.what());
        throw_java(env, error.what());
    } catch (...) {
        throw_java(env, "Unexpected error while generating a local reply.");
    }
    return nullptr;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_agentcodebase_app_MainActivity_nativeCountTokens(JNIEnv * env, jclass, jlong pointer, jstring jprompt) {
    auto * handle = reinterpret_cast<LocalModel *>(pointer);
    if (handle == nullptr || handle->model == nullptr || handle->context == nullptr) {
        throw_java(env, "The local model is not loaded.");
        return 0;
    }
    try {
        const std::string prompt = jstring_to_utf8(env, jprompt);
        if (prompt.empty()) return 0;
        std::lock_guard<std::mutex> guard(handle->mutex);
        std::vector<llama_token> tokens(prompt.size() + 8);
        int32_t token_count = llama_tokenize(handle->model, prompt.c_str(),
                static_cast<int32_t>(prompt.size()), tokens.data(),
                static_cast<int32_t>(tokens.size()), true, true);
        if (token_count < 0) {
            tokens.resize(static_cast<size_t>(-token_count));
            token_count = llama_tokenize(handle->model, prompt.c_str(),
                    static_cast<int32_t>(prompt.size()), tokens.data(),
                    static_cast<int32_t>(tokens.size()), true, true);
        }
        if (token_count <= 0) {
            throw_java(env, "Could not tokenize the local prompt.");
            return 0;
        }
        return static_cast<jint>(token_count);
    } catch (const std::exception & error) {
        LOGE("Prompt token count failed: %s", error.what());
        throw_java(env, error.what());
    } catch (...) {
        throw_java(env, "Unexpected error while counting local prompt tokens.");
    }
    return 0;
}

extern "C" JNIEXPORT void JNICALL
Java_com_agentcodebase_app_MainActivity_nativeDestroyModel(JNIEnv *, jclass, jlong pointer) {
    auto * handle = reinterpret_cast<LocalModel *>(pointer);
    if (handle == nullptr) return;
    {
        std::lock_guard<std::mutex> guard(handle->mutex);
        if (handle->context != nullptr) llama_free(handle->context);
        if (handle->model != nullptr) llama_free_model(handle->model);
        handle->context = nullptr;
        handle->model = nullptr;
    }
    delete handle;
}
