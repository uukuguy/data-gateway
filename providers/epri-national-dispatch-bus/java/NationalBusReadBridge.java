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

    static boolean featureRequest(String service, String method, Map<String,Object> params) {
        boolean container = "dcloud.bigdata.measure.CalculateConMeasHis".equals(service);
        if (!container && !"dcloud.bigdata.measure.CalculateDevMeasHis".equals(service)) return false;
        String prefix, metric = "00002001";
        switch (method) {
            case "PwrgridCalConMeas": prefix="0101"; metric="11032001"; break;
            case "PlantCalConMeas": prefix="0111"; metric="30022001"; break;
            case "SubstationCalConMeas": prefix="0112"; break;
            case "SectionCalConMeas": prefix="0401"; break;
            case "GeneratorCalDevMeasure": prefix="1101"; break;
            case "AclineCalDevMeasure": prefix="1201"; break;
            case "TransformerWindCalDevMeasure": prefix="1312"; break;
            case "BusbarCalDevMeasure": prefix="1301"; metric="00002202"; break;
            default: return false;
        }
        if (container != method.endsWith("ConMeas") || params.size()!=6 ||
            !Integer.valueOf(0).equals(params.get("dataType")) || !metric.equals(params.get("measType")) ||
            !((String)params.get("dataSourceId")).matches("0021[0-9]{6}")) return false;
        List<?> ids=(List<?>)params.get("ids");
        if (ids.size()!=1) return false;
        Map<?,?> id=(Map<?,?>)ids.get(0);
        String device=(String)id.get("sgDevId"), station=(String)id.get("sgStId");
        String suffix=prefix.equals("0101") ? "[0-9]{6}" : (prefix.equals("0111") || prefix.equals("0112")) ? "[0-9]{10}" :
            prefix.equals("0401") ? "[0-9]{10}([0-9]{4})?" : "[0-9]{14}";
        if (id.size()!=2 || !device.matches(prefix+suffix) ||
            !(prefix.equals("1201") ? station.matches("011[123][0-9]{10}") : "".equals(station))) return false;
        String start=(String)params.get("startTime");
        if (!start.matches("20[0-9]{2}-[0-9]{2}-01 00:00:00")) return false;
        java.time.YearMonth month=java.time.YearMonth.parse(start.substring(0,7));
        return month.isBefore(java.time.YearMonth.now(java.time.ZoneId.of("Asia/Shanghai"))) &&
            (month.atEndOfMonth()+" 23:59:59").equals(params.get("endTime"));
    }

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
                boolean feature = featureRequest(service, method, (Map<String,Object>)request.get("params"));
                if (!model && !sql && !measurement && !feature) throw new IllegalArgumentException("unaccepted read operation");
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
                String encoded = (measurement || feature) ? ((String)serialize.invoke(null,request.get("params"))) + ":::" + method : (String)serialize.invoke(null,body);
                Object response = invoke.invoke(proxy, head, encoded);
                result.put("success", response.getClass().getMethod("isIs_success").invoke(response));
                if (feature && !Boolean.TRUE.equals(result.get("success"))) {
                    String info = String.valueOf(response.getClass().getMethod("getErr_info").invoke(response));
                    // Never forward SDK diagnostics, which include internal routing and client details.
                    result.put("error", info.trim().startsWith("4005:No Auth") ?
                        "feature_access_denied" : "source_proxy_error");
                    System.out.println("NATIONAL_BUS_RESULT " + serialize.invoke(null, result));
                    System.out.flush();
                    continue;
                }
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
