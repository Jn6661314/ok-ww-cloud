using System;
using System.IO;
using System.Text;
using DuelLab;

Console.InputEncoding = Console.OutputEncoding = new UTF8Encoding(false);
var tables = Path.GetFullPath("..", AppContext.BaseDirectory);
Lab.RacePath(Path.Combine(tables, "race.bin.gz"));
Lab.LoadDecision(Path.Combine(tables, "decision.json.gz"));
Lab.Serve();
