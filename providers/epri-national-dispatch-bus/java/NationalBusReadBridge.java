import java.io.*;
import java.lang.reflect.*;
import java.util.*;

/** Read-only persistent bridge. Uses the site's existing SDK; compiles with Java 8 alone. */
public final class NationalBusReadBridge {
    private static final Set<String> SERVICES = new HashSet<String>(Arrays.asList(
        "dcloud.model.common.ConModel", "dcloud.model.dev.GenerateDevModel",
        "dcloud.model.dev.TransformDevModel", "dcloud.model.dev.TransmitDevModel",
        "dcloud.model.dev.DcDevModel", "dcloud.model.dev.DistributeDevModel"));

    private static final Set<String> CON_METHODS = new HashSet<String>(Arrays.asList(
        "PwrgridConMeasure","PlantConMeasure","SubstationConMeasure","SectionConMeasure","HvdcsysConMeasure","ConverterConMeasure"));
    private static final Set<String> DEV_METHODS = new HashSet<String>(Arrays.asList(
        "GeneratorDevMeasure","AclineDevMeasure","BusbarDevMeasure","TransformerWindDevMeasure"));

    public static Object normalize(Object value) {
        if (value instanceof Map) {
            Map<String,Object> output = new LinkedHashMap<String,Object>();
            for (Map.Entry<?,?> entry : ((Map<?,?>)value).entrySet())
                output.put(String.valueOf(entry.getKey()),normalize(entry.getValue()));
            return output;
        }
        if (value instanceof List) {
            List<Object> output = new ArrayList<Object>();
            for (Object item : (List<?>)value) output.add(normalize(item));
            return output;
        }
        if (value instanceof Double && !Double.isFinite((Double)value)) return String.valueOf(value);
        if (value instanceof Float && !Float.isFinite((Float)value)) return String.valueOf(value);
        return value;
    }

    public static void configureOutput() throws UnsupportedEncodingException {
        // Site locale may be unavailable; never let console encoding replace Chinese names with '?'.
        System.setOut(new PrintStream(new FileOutputStream(FileDescriptor.out), true, "UTF-8"));
    }

    @SuppressWarnings("unchecked")
    public static void main(String[] args) throws Exception {
        configureOutput();
        Class<?> json = Class.forName("com.alibaba.fastjson.JSON");
        Method parse = json.getMethod("parse", String.class);
        Method serialize = json.getMethod("toJSONString", Object.class);
        Class<?> busType = Class.forName("dcloud.common.InnerServiceBus.ServiceBus");
        Object bus = busType.getConstructor().newInstance();
        busType.getMethod("init").invoke(bus);
        Object proxy = busType.getMethod("locateService").invoke(bus);
        Class<?> headType = Class.forName("dcloud.common.api.ServiceHead");
        Method invoke = Class.forName("dcloud.common.proxy.DCloudOutProxy").getMethod("invoke", headType, String.class);
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
        String line;
        while ((line = reader.readLine()) != null) {
            Map<String, Object> result = new LinkedHashMap<String, Object>();
            try {
                if (line.length() > 65536) throw new IllegalArgumentException("request limit");
                Map<String, Object> request = (Map<String, Object>) parse.invoke(null, line);
                String service = (String) request.get("service");
                String method = (String) request.get("method");
                boolean model = SERVICES.contains(service) && "getDataList".equals(method);
                boolean sql = "dcloud.model.common.ConModel".equals(service) && "getDataListBySQL".equals(method);
                boolean measurement = ("dcloud.bigdata.measure.ConMeasureHis".equals(service) && CON_METHODS.contains(method)) ||
                    ("dcloud.bigdata.measure.DevMeasureHis".equals(service) && DEV_METHODS.contains(method));
                if (!model && !sql && !measurement) throw new IllegalArgumentException("unaccepted read operation");
                if (measurement) {
                    Map<String,Object> params = (Map<String,Object>)request.get("params");
                    List<?> ids = (List<?>)params.get("ids");
                    if (ids == null || ids.isEmpty() || ids.size() > 10 ||
                        ((Number)params.get("dataType")).intValue() != 0 ||
                        ((Number)params.get("interval")).intValue() != 1)
                        throw new IllegalArgumentException("bounded raw minute query required");
                }
                if (sql) {
                    Map<String,Object> params = (Map<String,Object>) request.get("params");
                    String text = ((String)params.get("sql")).trim();
                    // Only generated, single read statements enter through the internal authenticated bridge.
                    if (!text.startsWith("SELECT ") || text.indexOf(';') >= 0)
                        throw new IllegalArgumentException("single SELECT required");
                }
                String simple = service.substring(service.lastIndexOf('.') + 1);
                String bean = Character.toLowerCase(simple.charAt(0)) + simple.substring(1);
                Map<String, Object> body = new LinkedHashMap<String, Object>();
                body.put(bean + "." + method, request.get("params"));
                Object head = headType.getConstructor(String.class, String.class, String.class).newInstance("sg", service, null);
                String encoded = measurement ? ((String)serialize.invoke(null,request.get("params"))) + ":::" + method : (String)serialize.invoke(null,body);
                Object response = invoke.invoke(proxy, head, encoded);
                result.put("success", response.getClass().getMethod("isIs_success").invoke(response));
                Object raw = response.getClass().getMethod("getRet_body").invoke(response);
                // Legacy measurement result maps use JSONObject keys, which are not strict JSON names.
                Object parsed = raw instanceof String ? parse.invoke(null,raw) : raw;
                result.put("body",serialize.invoke(null,normalize(parsed)));
                // Keep detailed SDK errors on the site; caller receives a safe error category.
                if (!Boolean.TRUE.equals(result.get("success"))) result.put("error", "source_proxy_error");
            } catch (Exception error) {
                result.put("success", false);
                result.put("error", "bridge_call_failed");
            }
            System.out.println("NATIONAL_BUS_RESULT " + serialize.invoke(null, result));
            System.out.flush();
        }
        System.exit(0); // SDK threads otherwise keep the process alive after stdin closes.
    }
}
