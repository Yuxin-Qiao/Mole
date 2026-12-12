package main
import("context";"fmt";"os";"path/filepath";"testing";"time";"sync/atomic")
func TestAuditFoldWalkCost(t *testing.T){
 for _,n:=range []int{1000,10000}{
  path:=filepath.Join(t.TempDir(),"node_modules")
  if err:=os.Mkdir(path,0700);err!=nil{t.Fatal(err)}
  for i:=0;i<n;i++{if err:=os.WriteFile(filepath.Join(path,fmt.Sprintf("f%d.txt",i)),[]byte("a"),0600);err!=nil{t.Fatal(err)}}
  var dirs int64
  ctx:=context.Background()
  for i:=0;i<8;i++{
   old:=func()(int64,time.Duration){start:=time.Now();v,e:=getDirectorySizeFromDu(ctx,path);if e!=nil{t.Fatal(e)};return v,time.Since(start)}
   now:=func()(scanResult,time.Duration){start:=time.Now();v:=measureFoldedDirectory(ctx,path,newScanLimiter(1),&dirs);return v,time.Since(start)}
   var r scanResult
   var bytes int64
   var a,b time.Duration
   if i%2==0{bytes,a=old();r,b=now()}else{r,b=now();bytes,a=old()}
   if r.TotalSize!=bytes||r.TotalFiles!=int64(n)||r.State!=scanComplete{t.Fatalf("fold %+v bytes=%d want_files=%d",r,bytes,n)}
   if i>0{t.Logf("files=%d pair_ns=%d,%d bytes=%d",n,a,b,bytes)}
  }
  c,cancel:=context.WithCancel(ctx);cancel()
  r:=measureFoldedDirectory(c,path,newScanLimiter(1),&dirs)
  if r.State==scanComplete||!r.transientFailure{t.Fatalf("canceled fold %+v dirs=%d",r,atomic.LoadInt64(&dirs))}
 }
}
