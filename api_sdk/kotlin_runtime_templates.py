"""Templates for the Kotlin Retrofit/Gson runtime."""

import re

_RAW_BINARY = r"""
    public suspend fun <Req : Any> callRawBinary(
        api: ApiDefinition,
        request: Req,
        requestEncoder: (Req) -> Any?
    ): ByteArray = executeJson(api, request, requestEncoder)

"""
_MULTIPART = r"""
    public suspend fun <Resp : Any> callMultipart(
        api: ApiDefinition,
        fileFieldName: String,
        file: File,
        formFields: Map<String, Any?>,
        responseDecoder: (Any?) -> Resp
    ): Resp {
        require(api.protocol == ApiProtocol.MULTIPART) { "Expected a multipart API" }
        require(fileFieldName.isNotBlank() && fileFieldName !in formFields) { "Invalid multipart file field" }
        val fields = formFields.mapValues { (_, value) ->
            when (value) {
                null -> ""
                is String, is Number, is Boolean -> value.toString()
                else -> throw IllegalArgumentException("Multipart form fields must be scalar values")
            }
        }
        val multipart = MultipartBody.Builder().setType(MultipartBody.FORM).apply {
            for ((name, value) in fields) addFormDataPart(name, value)
            addFormDataPart(fileFieldName, file.name, file.asRequestBody(OCTET_STREAM.toMediaType()))
        }.build()
        val bytes = try {
            withContext(Dispatchers.IO) {
                Buffer().apply { multipart.writeTo(this) }.readByteArray()
            }
        } catch (error: IOException) {
            throw SdkException("Unable to encode multipart request", error)
        }
        val logFields = LinkedHashMap<String, Any?>().apply {
            putAll(fields)
            put(fileFieldName, mapOf("filename" to file.name, "byteCount" to file.length()))
        }
        apiLogger.logRequestData(api, logFields)
        val decoded = exchange(api, bytes, multipart.contentType().toString())
        return responseDecoder(unpack(api, decoded).data)
    }

"""

_TEMPLATES = {
    "ApiDefinition.kt": r"""
package @PACKAGE@

public enum class ApiProtocol { @PROTOCOLS@ }

public class ApiDefinition(
    val obfuscatedUri: String,
    val protocol: ApiProtocol,
    val defaultHeaders: Map<String, String>,
    val responseCodeKey: String,
    val responseMsgKey: String,
    val responseDataKey: String
)

public class BaseResponse<T>(val code: String, val msg: String, val data: T?)
""",
    "HttpTransport.kt": r"""
package @PACKAGE@

import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.http.Body
import retrofit2.http.HeaderMap
import retrofit2.http.POST
import retrofit2.http.Streaming
import retrofit2.http.Url

public class HttpRequest(
    val obfuscatedUri: String,
    val headers: Map<String, String>,
    val body: ByteArray
)

public class HttpResponse(
    val statusCode: Int,
    val headers: Map<String, String>,
    val body: ByteArray
)

public interface HttpTransport {
    suspend fun execute(request: HttpRequest): HttpResponse
}

private interface RetrofitWireApi {
    @Streaming
    @POST
    suspend fun post(
        @Url url: HttpUrl,
        @HeaderMap headers: Map<String, String>,
        @Body body: RequestBody
    ): Response<ResponseBody>
}

public class RetrofitHttpTransport(baseUrl: String) : HttpTransport {
    private val endpoint = baseUrl.trimEnd('/').plus('/').toHttpUrl().also {
        require(it.scheme == "https" && it.username.isEmpty() && it.password.isEmpty() &&
            it.query == null && it.fragment == null) { "Expected an HTTPS base URL without credentials, query or fragment" }
    }
    private val wire = Retrofit.Builder()
        .baseUrl(endpoint)
        .client(
            OkHttpClient.Builder()
                .followRedirects(false)
                .followSslRedirects(false)
                .retryOnConnectionFailure(false)
                .build()
        )
        .build()
        .create(RetrofitWireApi::class.java)

    override suspend fun execute(request: HttpRequest): HttpResponse {
        val path = request.obfuscatedUri
        require(path.startsWith('/') && !path.startsWith("//") && path.none { it == '?' || it == '#' || it == '\\' }) {
            "Expected a root-relative API path"
        }
        val url = endpoint.newBuilder().encodedPath(path).build()
        val headers = LinkedHashMap(request.headers)
        // An explicit value disables OkHttp's transparent ungzip; the SDK owns wire decoding.
        if (headers.keys.none { it.equals("Accept-Encoding", ignoreCase = true) }) {
            headers["Accept-Encoding"] = "identity"
        }
        val contentType = headers.entries.firstOrNull { it.key.equals("Content-Type", ignoreCase = true) }
            ?.value?.toMediaType() ?: OCTET_STREAM
        try {
            val response = wire.post(url, headers, request.body.toRequestBody(contentType))
            val responseHeaders = response.headers().let { all ->
                all.names().associateWith { name -> all[name].orEmpty() }
            }
            val bytes = if (response.isSuccessful) {
                response.body()?.let { body ->
                    withContext(Dispatchers.IO) { body.bytes() }
                } ?: ByteArray(0)
            } else {
                response.errorBody()?.close()
                ByteArray(0)
            }
            return HttpResponse(response.code(), responseHeaders, bytes)
        } catch (error: IOException) {
            throw SdkException("HTTP transport failed", error)
        }
    }

    private companion object {
        val OCTET_STREAM = "application/octet-stream".toMediaType()
    }
}
""",
    "JsonCodec.kt": r"""
package @PACKAGE@

import com.google.gson.GsonBuilder
import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import com.google.gson.stream.JsonReader
import com.google.gson.stream.JsonToken
import java.io.StringReader
import java.math.BigDecimal
import java.math.BigInteger

public interface JsonCodec {
    fun toJson(value: Map<String, Any?>): String
    fun fromJson(json: String): Map<String, Any?>
}

public class GsonJsonCodec : JsonCodec {
    override fun toJson(value: Map<String, Any?>): String = JsonWire.encode(value)

    override fun fromJson(json: String): Map<String, Any?> = JsonWire.decodeObject(json)
}

internal object JsonWire {
    private val gson = GsonBuilder().serializeNulls().create()
    private val elementAdapter = gson.getAdapter(JsonElement::class.java)

    fun encode(value: Any?): String = gson.toJson(toElement(value))

    fun decodeObject(json: String): Map<String, Any?> = JsonReader(StringReader(json)).use { reader ->
        require(reader.peek() == JsonToken.BEGIN_OBJECT) { "Expected a JSON object" }
        val root = elementAdapter.read(reader).asJsonObject
        require(reader.peek() == JsonToken.END_DOCUMENT) { "Unexpected data after the JSON object" }
        readObject(root)
    }

    private fun toElement(value: Any?): JsonElement = when (value) {
        null -> JsonNull.INSTANCE
        is String -> JsonPrimitive(value)
        is Boolean -> JsonPrimitive(value)
        is Byte, is Short, is Int, is Long, is BigDecimal, is BigInteger -> JsonPrimitive(value as Number)
        is Float -> {
            require(value.isFinite()) { "Non-finite JSON number" }
            JsonPrimitive(value)
        }
        is Double -> {
            require(value.isFinite()) { "Non-finite JSON number" }
            JsonPrimitive(value)
        }
        is Map<*, *> -> JsonObject().apply {
            for ((key, item) in value) {
                require(key is String) { "JSON object keys must be strings" }
                add(key, toElement(item))
            }
        }
        is List<*> -> JsonArray().apply { value.forEach { add(toElement(it)) } }
        is Array<*> -> JsonArray().apply { value.forEach { add(toElement(it)) } }
        else -> throw IllegalArgumentException("The adapter must return JSON values, not entity instances")
    }

    private fun readObject(value: JsonObject): Map<String, Any?> =
        value.entrySet().associateTo(LinkedHashMap()) { it.key to fromElement(it.value) }

    private fun fromElement(value: JsonElement): Any? = when {
        value.isJsonNull -> null
        value.isJsonObject -> readObject(value.asJsonObject)
        value.isJsonArray -> value.asJsonArray.map(::fromElement)
        else -> value.asJsonPrimitive.let {
            when {
                it.isBoolean -> it.asBoolean
                it.isString -> it.asString
                else -> readNumber(it.asString)
            }
        }
    }

    private fun readNumber(raw: String): Number {
        raw.toIntOrNull()?.let { return it }
        raw.toLongOrNull()?.let { return it }
        if (raw.any { it == '.' || it == 'e' || it == 'E' }) {
            raw.toDoubleOrNull()?.takeIf { it.isFinite() }?.let { return it }
        }
        return raw.toBigDecimal()
    }
}
""",
    "RequestCustomizationProcessor.kt": r"""
package @PACKAGE@

import @PACKAGE@.generated.SdkRequestCustomizationConfig
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream

internal class RequestCustomizationProcessor {
    fun usesPredefinedKey(uri: String): Boolean = uri in SdkRequestCustomizationConfig.requestPredefinedKeyUris

    fun clearCustomizationHeader(headers: MutableMap<String, String>) {
        headers.keys.removeAll { it.equals(SdkRequestCustomizationConfig.customizationHeaderName, ignoreCase = true) }
    }

    fun addCustomizationHeader(uri: String, headers: MutableMap<String, String>) {
        if (SdkRequestCustomizationConfig.customizationHeaderName.isBlank()) return
        SdkRequestCustomizationConfig.customizationHeaderValueByUri[uri]?.let { value ->
            headers[SdkRequestCustomizationConfig.customizationHeaderName] = value
        }
    }

    fun encodeForSend(uri: String, body: ByteArray): ByteArray {
        if (uri !in SdkRequestCustomizationConfig.requestGzipUris) return body
        return ByteArrayOutputStream().also { sink ->
            GZIPOutputStream(sink).use { it.write(body) }
        }.toByteArray()
    }

    fun decodeOnReceive(uri: String, body: ByteArray): ByteArray {
        if (uri !in SdkRequestCustomizationConfig.responseGzipUris) return body
        return try {
            GZIPInputStream(ByteArrayInputStream(body)).use { it.readBytes() }
        } catch (error: IOException) {
            throw SdkDecodeException("Invalid gzip response body", error)
        }
    }
}
""",
    "SdkException.kt": r"""
package @PACKAGE@

public open class SdkException(message: String, cause: Throwable? = null) : RuntimeException(message, cause)

public class SdkHttpException(val statusCode: Int) : SdkException("HTTP $statusCode")

public class SdkDecodeException(message: String, cause: Throwable? = null) : SdkException(message, cause)

public class SdkBusinessException(val code: String, val msg: String) : SdkException("Business error $code: $msg")
""",
    "SdkApiClient.kt": r"""
package @PACKAGE@

import @PACKAGE@.generated.SdkDefaultHeaders
import @PACKAGE@.generated.SdkRequestCustomizationConfig
import @PACKAGE@.generated.SdkRequestEncryptionConfig
import java.io.File
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.asRequestBody
import okio.Buffer

public class SdkApiClient(
    private val transport: HttpTransport,
    private val jsonCodec: JsonCodec = GsonJsonCodec(),
    loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig(),
    requestHeadersProvider: () -> Map<String, String> = { emptyMap() }
) {
    @Volatile private var sessionRequestHeadersProvider: () -> Map<String, String> = requestHeadersProvider

    fun setRequestHeadersProvider(provider: () -> Map<String, String>) {
        sessionRequestHeadersProvider = provider
    }

    private fun mergeRequestHeaders(defaults: Map<String, String>): LinkedHashMap<String, String> {
        val headers = linkedMapOf<String, String>()
        fun merge(values: Map<String, String>, dynamic: Boolean) {
            for ((key, value) in values) {
                val auth = key.equals("Authorization", ignoreCase = true) ||
                    key.equals(SdkDefaultHeaders.authorizationHeaderName, ignoreCase = true)
                if (auth && (!dynamic || value.isBlank())) continue
                headers.keys.removeAll { existing -> existing.equals(key, ignoreCase = true) }
                headers[key] = value
            }
        }
        merge(defaults, false)
        val dynamicHeaders = sessionRequestHeadersProvider()
        merge(dynamicHeaders, true)
        return headers
    }

    private val apiLogger = SdkApiLogger(loggingConfig)

@CRYPTO_FIELDS@    private val customization = RequestCustomizationProcessor()

    public suspend fun <Req : Any, Resp : Any> call(
        api: ApiDefinition,
        request: Req,
        requestEncoder: (Req) -> Any?,
        responseDecoder: (Any?) -> Resp
    ): Resp = responseDecoder(unpack(api, executeJson(api, request, requestEncoder)).data)

@RAW_BINARY@@MULTIPART@    private suspend fun <Req : Any> executeJson(
        api: ApiDefinition,
        request: Req,
        requestEncoder: (Req) -> Any?
    ): ByteArray {
        require(api.protocol == ApiProtocol.JSON) { "Expected a JSON API" }
        val payload = requestEncoder(request)
        apiLogger.logRequestData(api, payload)
        val json = if (customization.usesPredefinedKey(api.obfuscatedUri)) {
            require(payload is List<*> || payload is Array<*>) { "Expected the adapter's flattened JSON array" }
            JsonWire.encode(payload)
        } else {
            require(payload is Map<*, *>) { "Expected a JSON object from the request adapter" }
            val objectPayload = payload.entries.associateTo(LinkedHashMap<String, Any?>()) { (key, value) ->
                require(key is String) { "JSON object keys must be strings" }
                key to value
            }
            jsonCodec.toJson(objectPayload)
        }
        return exchange(api, json.toByteArray(Charsets.UTF_8), JSON)
    }

    private suspend fun exchange(
        api: ApiDefinition,
        plainBody: ByteArray,
        originalContentType: String
    ): ByteArray {
        val uri = api.obfuscatedUri
        val headers = mergeRequestHeaders(api.defaultHeaders)
        apiLogger.logCallStart(api)
        apiLogger.logRawRequestBody(api, "original", plainBody)
        customization.clearCustomizationHeader(headers)
        val originalTypeHeader = SdkRequestCustomizationConfig.beforeCryptoContentTypeHeaderName
        if (originalTypeHeader.isNotBlank()) headers[originalTypeHeader] = originalContentType
@REQUEST_KEY_HEADERS@@MIX_HEADERS@        customization.addCustomizationHeader(uri, headers)
        headers.keys.removeAll { it.equals(CONTENT_TYPE, ignoreCase = true) }
        headers[CONTENT_TYPE] = @CONTENT_TYPE@
@SIGN_PLAIN@        val payload = @ENCODE@
@SIGN_ENCRYPTED@        val wireBody = customization.encodeForSend(uri, payload)
        apiLogger.logNetworkRequest(api, uri, requestHeadersForLog(headers), wireBody)
        val httpResponse = transport.execute(HttpRequest(uri, headers.toMap(), wireBody))
        apiLogger.logNetworkResponse(api, httpResponse.headers, httpResponse.body)

        if (httpResponse.statusCode !in 200..299) {
            throw SdkHttpException(httpResponse.statusCode)
        }
        val uncompressed = customization.decodeOnReceive(uri, httpResponse.body)
        val decoded = @DECODE@
        apiLogger.logDecodedResponseBody(api, decoded)
        return decoded
    }

    private fun requestHeadersForLog(headers: Map<String, String>): Map<String, String> =
        headers.mapValues { (name, value) ->
            if (name.equals(SdkDefaultHeaders.authorizationHeaderName, ignoreCase = true) ||
                name.equals(SdkRequestCustomizationConfig.customizationHeaderName, ignoreCase = true)@REDACT_MIX@) {
                "<redacted>"
            } else {
                value
            }
        }

    private fun unpack(api: ApiDefinition, bytes: ByteArray): BaseResponse<Any?> {
        val envelopeMap = try {
            jsonCodec.fromJson(bytes.decodeToString(throwOnInvalidSequence = true))
        } catch (error: Exception) {
            throw SdkDecodeException("Invalid JSON response envelope", error)
        }
        val code = envelopeMap[api.responseCodeKey]?.toString().orEmpty()
        val msg = envelopeMap[api.responseMsgKey]?.toString().orEmpty()
        if (code != "0000") throw SdkBusinessException(code, msg)
        return BaseResponse(code, msg, envelopeMap[api.responseDataKey])
    }

    private companion object {
        const val CONTENT_TYPE = "Content-Type"
        const val OCTET_STREAM = "application/octet-stream"
        const val JSON = "application/json"
    }
}
""",
    "@SDK@.kt": r"""
package @PACKAGE@

public class @SDK@ private constructor(val apiClient: SdkApiClient) {
    public companion object {
        @JvmStatic
        public fun create(
            baseUrl: String = "@BASE_URL@",
            loggingConfig: SdkApiLoggingConfig = SdkApiLoggingConfig(),
            requestHeadersProvider: () -> Map<String, String> = { emptyMap() }
        ): @SDK@ = @SDK@(
            SdkApiClient(
                transport = RetrofitHttpTransport(baseUrl),
                jsonCodec = GsonJsonCodec(),
                loggingConfig = loggingConfig,
                requestHeadersProvider = requestHeadersProvider
            )
        )
    }
}
""",
}


def supports_kotlin_runtime(config):
    protocols = set(config._protocols)
    return (config.language == "kotlin" and config.http_library.lower() == "retrofit"
            and config.json_library.lower() == "gson"
            and "JSON" in protocols and protocols <= {"JSON", "MULTIPART"})


def kotlin_runtime_sources(config, escaped_base_url):
    encrypted = bool(config._crypto_algorithms)
    signed = config._has_integrity
    mixed = config._has_header_value_mix
    fields = []
    if encrypted:
        fields.append("    private val cryptoPipeline = CryptoPipeline()\n")
    if signed:
        fields.append("    private val integritySigner = IntegritySigner()\n")
    if mixed:
        fields.append("    private val headerValueMixer = HeaderValueMixer()\n")

    def signature(body):
        return (
            "        val signHeader = SdkRequestEncryptionConfig.integritySignHeader\n"
            "        headers.keys.removeAll { it.equals(signHeader, ignoreCase = true) }\n"
            f"        headers[signHeader] = integritySigner.sign({body})\n"
        )

    replacements = {
        "PACKAGE": config.package_name,
        "SDK": config.sdk_name,
        "BASE_URL": escaped_base_url,
        "PROTOCOLS": ", ".join(config._protocols),
        "RAW_BINARY": _RAW_BINARY.lstrip("\n") if config._has_non_protobuf_raw_binary_api else "",
        "MULTIPART": _MULTIPART.lstrip("\n") if "MULTIPART" in config._protocols else "",
        "CRYPTO_FIELDS": "".join(fields),
        "REQUEST_KEY_HEADERS": "        cryptoPipeline.writeRequestKeyHeaders(headers)\n" if encrypted else "",
        "MIX_HEADERS": "        headerValueMixer.applyHeaderValueMix(headers)\n" if mixed else "",
        "SIGN_PLAIN": signature("plainBody") if signed and config._integrity_before_encrypt else "",
        "SIGN_ENCRYPTED": signature("payload") if signed and not config._integrity_before_encrypt else "",
        "CONTENT_TYPE": "OCTET_STREAM" if encrypted else "originalContentType",
        "ENCODE": "cryptoPipeline.encrypt(plainBody)" if encrypted else "plainBody",
        "DECODE": "cryptoPipeline.decrypt(uncompressed, httpResponse.headers)" if encrypted else "uncompressed",
        "REDACT_MIX": (" ||\n                SdkRequestEncryptionConfig.headerValueMixObfuscatedKeys"
                       ".any { it.equals(name, ignoreCase = true) }") if mixed else "",
    }

    for name, template in _TEMPLATES.items():
        source = re.sub(r"@([A-Z_]+)@", lambda match: replacements[match[1]], template.lstrip("\n"))
        if name == "SdkApiClient.kt":
            if not (mixed or signed):
                source = source.replace(f"import {config.package_name}.generated.SdkRequestEncryptionConfig\n", "")
            if "MULTIPART" not in config._protocols:
                source = re.sub(r"^import (?:java.io|kotlinx.coroutines|okhttp3|okio)\.[^\n]+\n", "",
                                source, flags=re.MULTILINE)
        yield name.replace("@SDK@", config.sdk_name), source
