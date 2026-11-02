import java.nio.file.*;
import java.util.*;
import java.util.zip.*;
import java.io.*;
public class DamengExportTest {
  static void check(boolean b) { if (!b) throw new AssertionError(); }
  public static void main(String[] args) throws Exception {
    check(DamengExport.json(null).equals("null"));
    check(DamengExport.json("北京\n\"\\\t\u0000").equals("\"北京\\n\\\"\\\\\\t\\u0000\""));
    check(DamengExport.ident("A\"B").equals("\"A\"\"B\""));
    Properties cfg=new Properties();
    check(DamengExport.projection(cfg,"OWNER","TABLE").equals("*"));
    cfg.setProperty("columns.OWNER.TABLE","ID,NAME,LEVEL");
    check(DamengExport.projection(cfg,"OWNER","TABLE").equals("\"ID\",\"NAME\",\"LEVEL\""));
    for(String invalid:new String[]{"", "ID,", "ID,ID", "ID;DELETE", "ID, NAME", "*"}) {
      cfg.setProperty("columns.OWNER.TABLE",invalid);
      boolean rejected=false;
      try {DamengExport.projection(cfg,"OWNER","TABLE");} catch(IllegalArgumentException expected) {rejected=true;}
      check(rejected);
    }
    Path dir=Files.createTempDirectory("dm-export-test");
    try (DamengExport.Chunks c=new DamengExport.Chunks(dir, 2)) {
      c.row("[null,\"\",\"001\",\"1234567890.123456789\"]\n");
      c.row("[\"中文\",\"a\\nb\"]\n");c.row("[\"last\"]\n");c.finish();
      check(c.rows==3);check(c.records.size()==2);
      check(Files.exists(dir.resolve("part-00000.jsonl.gz")));
      String line;
      try(BufferedReader r=new BufferedReader(new InputStreamReader(new GZIPInputStream(Files.newInputStream(dir.resolve("part-00000.jsonl.gz"))),"UTF-8"))) {
        line=r.readLine();check(line.contains("1234567890.123456789"));check(r.readLine().contains("中文"));check(r.readLine()==null);
      }
      check(c.records.get(0).contains("\"rows\":2"));
    }
    Path partial=Files.createTempDirectory("dm-export-partial");
    try(DamengExport.Chunks c=new DamengExport.Chunks(partial, 2)){c.row("[\"incomplete\"]\n");}
    check(!Files.exists(partial.resolve("part-00000.jsonl.gz")));
    System.out.println("PASS: JSON escaping, null/empty, exact decimals, UTF-8, chunk rotation, partial publication");
  }
}
