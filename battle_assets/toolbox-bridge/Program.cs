using System.Collections;
using System.IO;
using System.Reflection;
using System.Runtime.Loader;
using System.Text;
using System.Text.RegularExpressions;

// Load the *selected installation's* public Toolbox services, not a vendored copy.
// Region selection is in memory only. The user's cfg.json is never rewritten.
Console.OutputEncoding = new UTF8Encoding(false);
try {
    if (args.Length < 3 || args.Length > 7 || args[1] is not ("Japan" or "Bilibili"))
        throw new ArgumentException("Usage: ToolboxModel <installation> <Bilibili|Japan> <modelId>");
    string home = Path.GetFullPath(args[0]), region = args[1];
    string[] paths=args.Skip(2).Select(a=>Regex.IsMatch(a,@"\A[0-9]{1,12}\z") ? "Servants/"+a : a).Distinct().ToArray();
    if(paths.Any(p=>!Regex.IsMatch(p,@"\A(?:Servants/(?:Camera/|Motion/)?|NoblePhantasm/(?:Sequence/)?)[0-9]{1,12}\z")))throw new ArgumentException("不支持的资源路径");
    if (!File.Exists(Path.Combine(home,"cfg.json"))) throw new InvalidDataException("Toolbox 尚未初始化 cfg.json");
    Directory.SetCurrentDirectory(home);
    AssemblyLoadContext.Default.Resolving += (context, name) => {
        var path = Path.Combine(home, Path.GetFileName(name.Name) + ".dll");
        return File.Exists(path) ? context.LoadFromAssemblyPath(path) : null;
    };
    var lib=AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(home,"FGOAssetToolBox.dll"));
    dynamic config=Activator.CreateInstance(lib.GetType("FGOAssetToolBox.Services.Config",true)!)!;
    dynamic server=((IEnumerable)config.Servers).Cast<dynamic>().Single(x => (string)x.Name == region);
    config.SelectedServer=server;
    IEnumerable? entries=null;
    foreach(var logical in paths){
    string cache=Path.Combine((string)server.WorkDir,"Download","Asset",logical);
    if (!File.Exists(cache)) {
        if(entries==null){await server.Init();
        var load=lib.GetType("FGOAssetToolBox.Services.ResourceSearch",true)!.GetMethod("LoadCatalog",new[]{typeof(string),typeof(string)})!;
        entries=(IEnumerable)load.Invoke(null,new[]{Path.Combine((string)server.WorkDir,"AssetStorage.txt"),region})!;}
        dynamic asset=entries.Cast<dynamic>().SingleOrDefault(a => (string)a.AssetName == logical) ?? throw new InvalidDataException("当前区服清单没有这项模型");
        await server.DownloadAsset(asset);
    }
    using var stream=File.OpenRead(cache);byte[] header=new byte[8];stream.ReadExactly(header);
    if(!header.AsSpan().SequenceEqual("UnityFS\0"u8)) throw new InvalidDataException("Toolbox 缓存不是 UnityFS");
    Console.WriteLine(region+" "+logical+" OK");}return 0;
} catch(Exception e) { Console.Error.WriteLine(e.GetBaseException().Message);return 1; }
