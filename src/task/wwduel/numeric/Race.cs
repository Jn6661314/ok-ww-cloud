using System;
using System.IO;
using System.IO.Compression;

namespace DuelLab {
public static partial class Lab {
    // Tashia, K deck. 26 target bins, 13 health bins, 50-point banking increments.
    // Remaining dice are encoded as a multiset so their order on screen is immaterial.
    internal const int RB=106, RT=27, RH=14, RM=73;
    static readonly Lazy<ushort[]> play=new Lazy<ushort[]>(()=>LoadRace(raceFile,RH,RT));
    static readonly Lazy<ushort[]> fineRace=new Lazy<ushort[]>(()=>LoadRace(fineRaceFile,27,53));
    static string raceFile,fineRaceFile;
    public static void RacePath(string file){
        raceFile=file;
        fineRaceFile=Path.Combine(Path.GetDirectoryName(file)??"","early-40117.bin.gz");
    }
    static ushort[] LoadRace(string file,int health,int targets){
        using var stream=new GZipStream(File.OpenRead(file),CompressionMode.Decompress);
        using var f=new BinaryReader(stream);
        if(f.ReadInt32()!=0x50117)throw new InvalidDataException("unknown table");
        var t=new ushort[health*targets*RM*RB];
        for(int i=0;i<t.Length;i++)t[i]=f.ReadUInt16();
        if(stream.ReadByte()!=-1)throw new InvalidDataException("incorrect race table dimensions");
        return t;
    }
    static int Pack(int mask,int hot){
        // canonical order 9,10,10,33,33,38
        return 1+(mask&1)+2*Count(mask&6)+6*Count(mask&24)+18*(mask>>5)+(hot>0?36:0);
    }
    static int Base(int hp,int target,int state=0)=>((hp*RT+target)*RM+state)*RB;
    static void MapRace(Gear g){
        if(g.n!=6||g.core!=1)return;
        MapDeck(g,new[]{9,10,10,33,33,38});
    }
    static void MapDeck(Gear g,int[] d){
        int[] map=new int[64];
        int used=0;
        for(int i=0;i<6;i++){
            int j=0;while(j<6&&(d[j]!=g.dice[i]||(used&(1<<j))!=0))j++;
            if(j==6)return;
            used|=1<<j;map[1<<i]=1<<j;
        }
        for(int m=1;m<64;m++)map[m]=map[m&(m-1)]|map[m&-m];
        g.map=map;
    }
    static double RaceChoice(Gear g,int bits,int hot,int points,int hp,int enemy,int kept,out bool roll,ushort[] fine=null){
        var z=fine??play.Value;
        int health=fine==null?500:250,step=fine==null?200:100;
        int h=Math.Clamp((hp+health/2)/health,1,6500/health);
        int q=Math.Clamp((enemy+step/2)/step,1,5200/step);
        int b=Math.Clamp((points+q*step-enemy+25)/50,0,q*step/50-1);
        int start=fine==null?Base(h,q):((h*53+q)*RM)*RB;
        int m=Pack(bits==0?63:g.map[bits],bits==0?1:hot);
        int a=z[start+b],c=z[start+m*RB+b];
        roll=c>a;
        return Math.Max(a,c)*.1+(roll?0:.001)-kept*.00001;
    }
}
}
