import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.*;
import java.sql.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.zip.*;

/** Read-only JDBC -> self-describing, lossless JSON-array lines. Java 8+. */
public class DamengExport {
  static final java.nio.charset.Charset UTF8=StandardCharsets.UTF_8;
  static String json(String s) {
    if(s==null)return "null";
    StringBuilder b=new StringBuilder(s.length()+16).append('"');
    for(int i=0;i<s.length();i++){
      char ch=s.charAt(i);
      switch(ch){case '"':b.append("\\\"");break;case '\\':b.append("\\\\");break;
        case '\n':b.append("\\n");break;case '\r':b.append("\\r");break;case '\t':b.append("\\t");break;
        default: if(ch<32)b.append(String.format("\\u%04x",(int)ch));else b.append(ch);}
    }
    return b.append('"').toString();
  }
  static String ident(String s){return '"'+s.replace("\"","\"\"")+'"';}
  static String hash(Path p)throws Exception{
    MessageDigest d=MessageDigest.getInstance("SHA-256");byte[] buf=new byte[1024*1024];
    try(InputStream in=Files.newInputStream(p)){int n;while((n=in.read(buf))!=-1)d.update(buf,0,n);}
    return hex(d.digest());
  }
  static String hex(byte[] v){StringBuilder b=new StringBuilder();for(byte x:v)b.append(String.format("%02x",x&255));return b.toString();}
  static String hashText(String v)throws Exception{return hex(MessageDigest.getInstance("SHA-256").digest(v.getBytes(UTF8)));}
  static void atomic(Path p,String text)throws Exception{
    Path tmp=p.resolveSibling(p.getFileName()+".partial");Files.write(tmp,text.getBytes(UTF8));
    try{Files.move(tmp,p,StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);}
    catch(AtomicMoveNotSupportedException e){Files.move(tmp,p,StandardCopyOption.REPLACE_EXISTING);}
  }
  static class FastGzip extends GZIPOutputStream {
    FastGzip(OutputStream out)throws IOException{super(out,1024*1024);def.setLevel(Deflater.BEST_SPEED);}
  }
  static class Chunks implements AutoCloseable {
    final Path dir;final int maxRows;long rows=0,chunkRows=0,uncompressed=0;int index=0;
    OutputStream stream;Path partial;final List<String>records=new ArrayList<>();
    Chunks(Path dir,int maxRows)throws IOException{this.dir=dir;this.maxRows=maxRows;Files.createDirectories(dir);}
    void row(String text)throws Exception{
      if(stream==null){partial=dir.resolve(String.format("part-%05d.jsonl.gz.partial",index));stream=new FastGzip(new BufferedOutputStream(Files.newOutputStream(partial),4*1024*1024));}
      byte[] b=text.getBytes(UTF8);stream.write(b);rows++;chunkRows++;uncompressed+=b.length;
      if(chunkRows>=maxRows)publish();
    }
    void publish()throws Exception{
      if(stream==null)return;stream.close();stream=null;
      Path dest=dir.resolve(String.format("part-%05d.jsonl.gz",index));Files.move(partial,dest,StandardCopyOption.REPLACE_EXISTING);
      records.add("{\"file\":"+json(dest.getFileName().toString())+",\"rows\":"+chunkRows+",\"bytes\":"+Files.size(dest)+",\"sha256\":"+json(hash(dest))+"}");
      atomic(dir.resolve("progress.json"),"{\"rows\":"+rows+",\"chunks\":"+records.size()+",\"updated_at\":"+json(Instant.now().toString())+"}");
      index++;chunkRows=0;partial=null;
    }
    void finish()throws Exception{publish();}
    public void close()throws IOException{if(stream!=null){stream.close();stream=null;}}
  }
  static synchronized void log(String event,String table,String detail){System.out.println(Instant.now()+" "+event+" "+table+" "+detail);System.out.flush();}
  static void cleanIncomplete(Path dir)throws Exception{
    if(Files.exists(dir))try(java.util.stream.Stream<Path> paths=Files.walk(dir)){
      for(Path x:(Iterable<Path>)paths.sorted(Comparator.reverseOrder())::iterator)Files.delete(x);
    }
    Files.createDirectories(dir);
  }
  static String catalog(Connection c,String sql,String owner,String table)throws Exception{
    List<String> rows=new ArrayList<>();try(PreparedStatement s=c.prepareStatement(sql)){
      s.setQueryTimeout(60);s.setString(1,owner);s.setString(2,table);
      try(ResultSet rs=s.executeQuery()){
        ResultSetMetaData m=rs.getMetaData();int n=m.getColumnCount();
        while(rs.next()){
          StringJoiner row=new StringJoiner(",","{","}");
          for(int i=1;i<=n;i++)row.add(json(m.getColumnLabel(i))+":"+json(rs.getString(i)));
          rows.add(row.toString());
        }
      }
    }return "["+String.join(",",rows)+"]";
  }
  static String projection(Properties cfg,String owner,String table) {
    String value=cfg.getProperty("columns."+owner+"."+table);
    if(value==null)return "*";
    List<String> names=new ArrayList<>();Set<String> seen=new HashSet<>();
    for(String column:value.split(",",-1)) {
      if(!column.matches("[A-Za-z_][A-Za-z0-9_]*")||!seen.add(column.toUpperCase(Locale.ROOT)))
        throw new IllegalArgumentException("Invalid or duplicate projection column");
      names.add(ident(column));
    }
    return String.join(",",names);
  }
  static void table(Properties cfg,String[] item,Path root,int limit)throws Exception{
    String owner=item[0],name=item[1],key=owner+"."+name;
    if(!owner.matches("[A-Za-z_][A-Za-z0-9_]*")||!name.matches("[A-Za-z_][A-Za-z0-9_]*"))throw new IllegalArgumentException("Invalid identifier");
    String selected=projection(cfg,owner,name);
    String identity=hashText((selected.equals("*")?"":selected+"|")+cfg.getProperty("source_id")+"|"+cfg.getProperty("url")+"|"+String.join("\t",item)+"|limit="+limit);
    Path dir=root.resolve(key),done=dir.resolve("table.json");
    if(Files.exists(done)&&Files.exists(dir.resolve("identity.txt"))&&new String(Files.readAllBytes(dir.resolve("identity.txt")),UTF8).equals(identity)){
      // Resume only completed tables whose every compressed chunk still matches its checksum.
      boolean valid=true;Path sums=dir.resolve("SHA256SUMS");
      if(!Files.exists(sums))valid=false;
      else for(String line:Files.readAllLines(sums,UTF8))if(!line.isEmpty()){
        String[] parts=line.split("  ",2);Path file=dir.resolve(parts[1]);
        if(!Files.exists(file)||!hash(file).equals(parts[0])){valid=false;break;}
      }
      if(valid){log("SKIP",key,"verified complete");return;}
    }
    cleanIncomplete(dir);String started=Instant.now().toString();log("START",key,"");
    try(Connection c=DriverManager.getConnection(cfg.getProperty("url"),cfg.getProperty("user"),cfg.getProperty("password"))){
      c.setAutoCommit(false);try{c.setReadOnly(true);}catch(SQLException ignored){}
      String indexes=catalog(c,"SELECT INDEX_NAME,COLUMN_NAME,COLUMN_POSITION FROM ALL_IND_COLUMNS WHERE TABLE_OWNER=? AND TABLE_NAME=? ORDER BY INDEX_NAME,COLUMN_POSITION",owner,name);
      String keys=catalog(c,"SELECT C.CONSTRAINT_NAME,C.CONSTRAINT_TYPE,K.COLUMN_NAME,K.POSITION FROM ALL_CONSTRAINTS C JOIN ALL_CONS_COLUMNS K ON C.OWNER=K.OWNER AND C.CONSTRAINT_NAME=K.CONSTRAINT_NAME WHERE C.OWNER=? AND C.TABLE_NAME=? AND C.CONSTRAINT_TYPE IN ('P','U') ORDER BY C.CONSTRAINT_NAME,K.POSITION",owner,name);
      String columns=catalog(c,"SELECT COLUMN_NAME,DATA_TYPE,DATA_LENGTH,DATA_PRECISION,DATA_SCALE,NULLABLE,DATA_DEFAULT,COLUMN_ID FROM ALL_TAB_COLUMNS WHERE OWNER=? AND TABLE_NAME=? ORDER BY COLUMN_ID",owner,name);
      String comments=catalog(c,"SELECT COLUMN_NAME,COMMENTS FROM ALL_COL_COMMENTS WHERE OWNER=? AND TABLE_NAME=? AND COMMENTS IS NOT NULL",owner,name);
      String tableComments=catalog(c,"SELECT TABLE_TYPE,COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER=? AND TABLE_NAME=?",owner,name);
      String sql="SELECT "+selected+" FROM "+ident(owner)+"."+ident(name)+(limit>0?" WHERE ROWNUM<="+limit:"");
      try(Statement s=c.createStatement(ResultSet.TYPE_FORWARD_ONLY,ResultSet.CONCUR_READ_ONLY)){
        s.setQueryTimeout(7200);s.setFetchSize(2000);
        try(ResultSet rs=s.executeQuery(sql);Chunks chunks=new Chunks(dir,100000)){
          ResultSetMetaData m=rs.getMetaData();int n=m.getColumnCount();List<String> exported=new ArrayList<>();int[]types=new int[n];
          for(int i=1;i<=n;i++){types[i-1]=m.getColumnType(i);exported.add("{\"name\":"+json(m.getColumnName(i))+",\"jdbc_type\":"+types[i-1]+",\"type_name\":"+json(m.getColumnTypeName(i))+",\"precision\":"+m.getPrecision(i)+",\"scale\":"+m.getScale(i)+",\"encoding\":"+json(binary(types[i-1])?"base64":"text")+"}");}
          atomic(dir.resolve("schema.json"),"{\"schema\":"+json(owner)+",\"table\":"+json(name)+",\"columns\":["+String.join(",",exported)+"],\"source_columns\":"+columns+",\"primary_and_unique_keys\":"+keys+",\"source_indexes\":"+indexes+",\"column_comments\":"+comments+",\"table_comments\":"+tableComments+"}");
          while(rs.next()){
            StringBuilder row=new StringBuilder(1024).append('[');
            for(int i=1;i<=n;i++){
              if(i>1)row.append(',');String v;
              if(binary(types[i-1])){byte[]b=rs.getBytes(i);v=b==null?null:Base64.getEncoder().encodeToString(b);}
              else v=rs.getString(i);
              row.append(json(v));
            }
            row.append("]\n");chunks.row(row.toString());
            if(chunks.rows%1000000==0)log("ROWS",key,Long.toString(chunks.rows));
          }
          chunks.finish();
          List<String>sums=new ArrayList<>();
          sums.add(hash(dir.resolve("schema.json"))+"  schema.json");
          try(DirectoryStream<Path> files=Files.newDirectoryStream(dir,"part-*.jsonl.gz")){for(Path file:files)sums.add(hash(file)+"  "+file.getFileName());}
          atomic(dir.resolve("SHA256SUMS"),String.join("\n",sums)+"\n");
          atomic(dir.resolve("identity.txt"),identity);
          atomic(done,"{\"format_version\":1,\"schema\":"+json(owner)+",\"table\":"+json(name)+",\"scope_decision\":"+json(item.length>2?item[2]:"")+",\"source_id\":"+json(cfg.getProperty("source_id"))+",\"source_expected_rows_metadata\":"+json(item.length>3?item[3]:"")+",\"limit\":"+limit+",\"rows\":"+chunks.rows+",\"uncompressed_bytes\":"+chunks.uncompressed+",\"started_at\":"+json(started)+",\"completed_at\":"+json(Instant.now().toString())+",\"selection_policy\":"+json(selected.equals("*")?"full_selected_table_or_year_named_table":"explicit_business_columns")+",\"projection\":"+json(selected)+",\"consistency\":\"single_select_per_table_no_global_snapshot_claim\",\"chunks\":["+String.join(",",chunks.records)+"]}");
          log("DONE",key,"rows="+chunks.rows+" chunks="+chunks.records.size());
        }
      }finally{c.rollback();}
    }
  }
  static boolean binary(int type){return type==Types.BINARY||type==Types.VARBINARY||type==Types.LONGVARBINARY||type==Types.BLOB;}
  public static void main(String[]args)throws Exception{
    if(args.length<3)throw new IllegalArgumentException("config.properties tables.tsv output [workers] [maxRowsPerTable]");
    Properties cfg=new Properties();try(Reader r=Files.newBufferedReader(Paths.get(args[0]),UTF8)){cfg.load(r);}
    Class.forName("dm.jdbc.driver.DmDriver");
    Path root=Paths.get(args[2]);Files.createDirectories(root);int workers=args.length>3?Integer.parseInt(args[3]):4;int limit=args.length>4?Integer.parseInt(args[4]):0;
    List<String> lines=Files.readAllLines(Paths.get(args[1]),UTF8);AtomicInteger failures=new AtomicInteger();ExecutorService pool=Executors.newFixedThreadPool(workers);
    for(String line:lines){if(line.trim().isEmpty()||line.startsWith("#"))continue;final String[]item=line.split("\t",-1);
      pool.submit(()->{try{table(cfg,item,root,limit);}catch(Exception e){failures.incrementAndGet();log("ERROR",item[0]+"."+item[1],e.getClass().getSimpleName()+": "+e.getMessage());}});
    }
    pool.shutdown();pool.awaitTermination(7,TimeUnit.DAYS);
    atomic(root.resolve("export-status.json"),"{\"complete\":"+(failures.get()==0)+",\"failed_tables\":"+failures.get()+",\"tables_requested\":"+lines.stream().filter(x->!x.trim().isEmpty()&&!x.startsWith("#")).count()+",\"limited_trial\":"+(limit>0)+",\"completed_at\":"+json(Instant.now().toString())+"}");
    if(failures.get()!=0)System.exit(1);
  }
}
