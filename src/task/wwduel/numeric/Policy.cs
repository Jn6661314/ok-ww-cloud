using System;
using System.Numerics;
using System.IO;
using System.IO.Compression;
using System.Text.Json;
namespace DuelLab {
public static partial class Lab {
    static readonly double[] Risk={0.92,1.0,1.07,0.98,1.14,1.025,.98,1.105,1.015,1.15};
    // These adjustments operate on the *remaining* dice, including the holder
    // of a special pip. Copying switches off immediately after the first hot roll.
    static double Leverage(Gear g,int bits,int n,int bank,int hot,int rule,int phase,int hp,int cap,int target){
        var c=g.tune;
        double adj=0;
        if(n==0){
            adj=c[6];
            if(rule==40410||rule==40412&&phase>=1)adj+=c[11]*Math.Min(cap-hp,rule==40410?300:500);
        }else{
            int dark=0,obs=0;
            for(int m=bits;m!=0;m&=m-1){
                int id=g.dice[First(m)];
                if(id==9&&hot==0)dark=1;
                if(id==10)obs++;
            }
            if(n==1)adj+=c[0];
            if(n==2)adj+=c[1];
            if(n==3)adj+=c[2];
            if(n>=4)adj+=c[3];
            if(dark!=0)adj+=n==2?c[4]:c[5];
            if(obs==2)adj+=c[7];
            if((n&1)==0&&g.core==4)adj+=c[10];
        }
        if(bank>=target-400)adj+=c[8];
        if(hp<=1300)adj+=c[9];
        return adj;
    }
    // Per-opponent continuation preferences. Identical inputs are available
    // from the board and in simulation. No peeking at the next random draw.
    static double Situational(Gear g,int bits,int left,int settle,int target,int hp,int health,
                               int hot,int phase,int round,int cap,int bank,int n) {
        var c=g.tune;
        double change=0;
        if(hp*3<=health)change+=c[13];
        if(hp<=1600)change+=c[14];
        if(target<=1100)change+=c[15];
        if(settle+600>=Math.Min(target,cap))change+=c[16];
        if(round==1)change+=c[17];
        if(phase>=1)change+=c[18];
        if(hot!=0)change+=c[19]+(left==0?0:left<=2?c[20]:c[21]);
        if(left!=0&&hot==0){
            for(int k=bits;k!=0;k&=k-1)if(g.dice[First(k)]==9){
                change+=left<=1?c[22]:left==2?c[23]:left==3?c[24]:c[25]; break;
            }
        }
        if(bank>0)change+=c[26]*Math.Min(3,bank*.001);
        if(left!=0)change+=c[27]*n;
        return change;
    }
    static double PoolBonus(Gear g,int bits,int bank,int hot,int yellow,Span<int> f,int elixir) {
        int n=Count(bits),dark=0,obs=0,green=0,blue=0,sure=0;
        double lift=0;
        for(;bits!=0;bits&=bits-1){
            int i=First(bits),d=g.dice[i];
            if(d==9&&hot==0)dark++;
            if(d==10)obs++;
            if(d==38)green++;
            if(d==33)blue++;
            if(d==35&&(yellow&(1<<i))==0){
                if(f[i]==1||f[i]==5)sure++;else if(n==1&&f[i]!=elixir)return -bank-1000;
            }
            if((d==2&&elixir>0&&hot==0)||d==26&&n>0)lift+=65;
            if(d==14)lift+=n>=3?60:25;
        }
        if(sure>0&&n<=3)lift+=bank*(n==1?.67:n==2?.38:.18)+100;
        if(n==3&&dark==1&&obs==2)
            lift+=(g.core==4?150:520)+(g.core==4?.10:.11)*bank;
        else if(dark==1&&n>=2){
            if(g.core==4)lift+=(n==2?.33:n==3?.11:.01)*bank+230;
            else if(n==2)lift-=bank*.22;
            else if(g.core!=5)lift+=120;
        }else if(g.core==4&&obs==2)lift+=(n==2?.18:.05)*bank+95;
        lift+=(green+.5*blue)*(n==1?.12*bank+95:n<=3?70:32);
        return lift;
    }
    static int Count(int bits)=>BitOperations.PopCount((uint)bits);
    // Before a hot roll the gold die copies one of the two weighted dice.
    // Keep this bonus local to the Deep Rock final where it was evaluated.
    static bool GoldAndColours(Gear g,int bits){
        int seen=0;
        for(;bits!=0;bits&=bits-1)
            seen|=g.dice[First(bits)] switch {9=>1,33=>2,38=>4,_=>0};
        return seen==7;
    }
    static int First(int bits)=>BitOperations.TrailingZeroCount((uint)bits);
    static int Parity(int faces)=>((faces&21)!=0?1:0)+((faces&42)!=0?2:0);
    static int Reflect(int rule,int phase)=>rule==40308?200:rule==40408&&phase>=1?100:0;
    static double Ev(int profile,int remaining,int points){
        var r=Values[profile][Math.Min(6,remaining)-1];
        int ix=Math.Clamp(points/25,0,159);
        return r[ix]+(r[ix+1]-r[ix])*(points-25*ix)/25.0+Math.Max(0,remaining-6)*115;
    }
    // "Hot" occurs only on pressing reroll with an empty pool.
    static int Hot(Gear g,int rule,int bank,int hot) {
        int extra=(g.core==2&&g.level==3?450:0)+(g.Has(22)?100:0);
        if(hot==0&&g.Has(23))extra+=bank/10;
        if(rule==40110)extra+=bank/5;
        return extra;
    }
    // The live bank already contains earlier boosts. Only points earned
    // while blazing receive the level-three bonus, never the whole turn.
    static int Credit(Gear g,in Turn t,int points) =>
        g.core==6 && g.level==3 && t.blazing ? points+points/5 : points;
    static int ShopPoints(Gear g,int bank) =>
        bank<900 && g.Has(25) ? 150 : bank>1200 && g.Has(26) ? bank/10 : 0;
    static int End(Gear g,in Turn t,int rule,int phase,int bank,int faces,int left,int marks){
        int s=bank, par=Parity(faces);
        if(g.Has(7)&&par==3)s+=100;
        if(g.Has(8)&&par==1)s+=120;
        if(g.Has(9)&&par==2)s+=200;
        if(g.Has(14)&&left==3)s+=150;
        s+=ShopPoints(g,bank);
        if(rule==40404&&phase>=1)s+=75*Count(faces);
        if(rule==40303&&s<300)s+=300;
        if(rule==40110&&t.hot==0)s=s*3/5;
        if(rule==40206&&s<500)s=0;
        return s+(g.core==7&&g.level==3?50*marks:0);
    }
    // The extra shop-only tables remain optional. Both runners share Tashia's tables.
    internal delegate double EndPolicy(Gear g,int rule,int bits,in Turn t,int bank,int hp,int enemy,
                                       int round,int stage,int heal,int kept,int vials,int direct,int cost,out bool roll);
    internal static EndPolicy OfflinePolicy {get;set;}
    // Fitted on paired continuations from the same board. A positive margin
    // estimates how many seconds rerolling saves, including time lost to defeats.
    public sealed class DecisionModel {
        public double init;
        public double[][][] trees;
        public double Advantage(ReadOnlySpan<int> features){
            double value=init;
            foreach(var tree in trees){
                var node=tree[0];
                while(node[0]>=0){
                    // Training stores signed feature values as biased unsigned counters.
                    int x=Math.Clamp(features[(int)node[0]],-30000,30000)+30000;
                    node=tree[(int)node[x<=node[1]?2:3]];
                }
                value+=node[1];
            }
            return value;
        }
    }
    static DecisionModel decision;
    public static void LoadDecision(string file){
        using var stream=new GZipStream(File.OpenRead(file),CompressionMode.Decompress);
        decision=JsonSerializer.Deserialize<DecisionModel>(stream,new JsonSerializerOptions{IncludeFields=true});
        if(decision?.trees==null || decision.trees.Length==0)throw new InvalidDataException("invalid decision model");
    }
    static Move Adapt(in Fighter p,in Fighter q,in Turn t,int rule,int round,int active,Span<int> f,
                      int yellow,Move best,Move bank,Move risk,double cut,int bars){
        // Preserve lethal moves, forced rolls, damage ceilings and last-round rules.
        if(best.mask==0 || risk.mask==0 || bank.mask==0 || best.direct+best.settle>=q.hp ||
           bank.direct+bank.settle>=q.hp || (rule==40112 && t.hot==0) ||
           (rule==40206 && bank.value+t.points<500) || (rule==40114 && bank.settle>=q.cap/4) ||
           (rule==40203 && round==4) || (rule==40106 && Count(active^risk.mask)==1))return best;
        if(best.reroll)risk=best;else bank=best;
        bool hot=active==risk.mask;
        int next=hot?(1<<p.gear.n)-1:active^risk.mask;
        int dark=0,obs=0,sticky=0,colour=0,extra=0;
        for(int m=next;m!=0;m&=m-1){
            int i=First(m),d=p.gear.dice[i];
            if(d==9 && !hot && t.hot==0)dark++;
            if(d==10)obs++;
            if(d==35 && (yellow&(1<<i))==0 && i<f.Length)sticky=f[i];
            if(d==33 || d==38)colour++;
            if(d==2 && !hot && t.hot==0)extra++;
        }
        int damage=bank.direct+bank.settle, foe=q.hp-damage, remain=bars-1-q.stage;
        int gain=(int)Math.Clamp(Math.Round(risk.util-bank.util),-8000,8000);
        int hits=p.gear.core==3 && t.vials+risk.elix<(p.gear.level==3?4:3)?1:0;
        ReadOnlySpan<int> features=stackalloc int[40]{
            p.hp,p.cap,q.hp,q.cap,foe,remain,q.stage,round,
            damage,risk.settle,risk.direct,bank.direct,risk.cost,bank.cost,risk.heal,bank.heal,
            Count(next),hot?1:0,t.hot,t.taken,t.points,Count(active),p.gear.core,
            dark,obs,sticky,colour,extra,gain,best.reroll?1:0,hits,rule%1000,
            foe+remain*q.cap,p.hp-foe-remain*q.cap,q.hp-risk.settle-risk.direct,
            risk.settle+risk.direct-damage,Count(risk.mask)-Count(bank.mask),risk.energy,p.heat2,p.marks
        };
        double advantage=decision.Advantage(features);
        if(!best.reroll && advantage>cut)return risk;
        if(best.reroll && advantage< -cut)return bank;
        return best;
    }
    static Move Choose(in Fighter p,in Fighter q,Span<int> f,int active,in Turn t,
                       int rule,int phase,int round,int profile,bool player,int yellow,int[] legal=null,Move[] export=null,
                       double? cut=null,int bars=0){
        Gear g=p.gear;
        int all=Count(active), star=0, twos=0;
        for(int i=0;i<g.n;i++)if((active&(1<<i))!=0){
            int id=g.dice[i];
            if(id==14&&f[i]==1&&!t.star)star=1<<i;
            if(f[i]==2&&(id==26||((id==29||id==30)&&p.marks>0)||
                (p.marks>=3&&(p.marks==4||t.taken==0))))twos|=1<<i;
        }
        int reflection=Reflect(rule,phase);
        double risk=Risk[g.policy];
        if(g.policy==4 && p.hp>=q.hp)risk=1.015;
        int stopCost=g.policy==3?55:g.policy==0?25:0;
        if(g.policy==8)risk=p.hp<=1450?1.16:1.0;
        int cap=rule==40114?Math.Max(1,q.cap/4):int.MaxValue;
        int gainPercent=100+(g.Has(27)&&round<=2?10:0)+(g.Has(29)?5:0)+
            (g.Has(16)&&p.hp*q.cap<q.hp*p.cap?10:0);
        if(rule==40103&&round>=5)gainPercent+=30;
        if(rule==40402&&phase>=1&&t.hot>0)gainPercent+=15;
        if(rule==40408&&round%2==1)gainPercent-=15;
        if(rule==40412&&round<=2)gainPercent-=30;
        Move best=new Move{util=double.NegativeInfinity};
        Move bank=best,push=best,hold=best;
        bool lastRevive=player && rule==40109 && round==3;
        bool adaptive=player && cut is >=0 and <=1500 && q.stage>=0 && q.stage<bars && bars<=8;
        Span<int> codes=stackalloc int[256]; codes[0]=0;
        var table=Hands[profile];
        int m=0;
        while(m!=active){
            m=(m-active)&active;
            int code=codes[m&(m-1)]+Units[f[First(m)]];
            codes[m]=code;
            if(legal!=null && Array.IndexOf(legal,m)<0)continue;
            Shape h=table[codeIndex[code]];
            bool wild=false,free=false;
            if((m&star)!=0){
                for(int u=2;u<=6;u++){
                    Shape alt=table[codeIndex[code-1+Units[u]]];
                    if(alt.score>h.score){h=alt;wild=true;}
                }
            }
            if(h.score==0){
                if((twos&m)!=0) {
                    int others=code-9*Count(twos&m);
                    h=others==0?new Shape{score=1,flags=8}:table[codeIndex[others]];
                }
                if(h.score==0 && rule==40304 && all==1 && (f[First(m)]==2||f[First(m)]==6)){
                    h.score=1;free=true;
                }
                if(h.score==0)continue;
            }
            int n=Count(m),left=all-n;
            if((rule==40106&&n<2)||(rule==40108&&n>4))continue;
            bool run=(h.flags&1)!=0,kind=(h.flags&2)!=0,group=kind||(h.flags&4)!=0||h.pairs>0;
            if(g.core==3&&h.elix>Math.Max(0,(g.level==3?4:3)-t.vials))continue;
            int score=h.score-1, mult=100, add=0,direct=0,heal=0,cost=0,heat=0,vials=0,extra=0;
            int faces=0,sum=0,used=t.used;
            if(g.Has(42))direct+=20*n;
            if(g.Has(43)&&group)heal+=100*(h.pairs>0?h.pairs:1);
            if(g.Has(45)&&t.taken==0)direct+=30*n;
            if(g.Has(1))score+=h.ones*25;
            if(g.Has(2))score+=h.fives*25;
            if(run&&g.Has(3))add+=h.straightbase/10;
            // The clock boosts the elixir group only, excluding loose ones and fives.
            if(group&&g.Has(4))add+=(g.core==3?h.score-1-100*h.ones-50*h.fives:h.pairs>0?h.pairbase:score)/10;
            if(g.Has(5)&&n>=4&&(used&1)==0){add+=100;used|=1;}
            if(g.Has(6)&&n<=2&&(used&2)==0){add+=100;used|=2;}
            if(g.Has(10)&&kind&&(used&4)==0){add+=120;used|=4;}
            if(g.Has(11)&&t.taken==2)direct+=100;
            if(g.Has(12)&&n==2&&(h.flags&8)!=0)mult+=30;
            if(g.Has(13)&&n==3)add+=100;
            if(g.Has(15))add+=10*n;
            if(g.Has(17)&&t.taken==0&&q.hp*10<q.cap*3)add+=150;
            if(g.Has(19)&&t.taken==0&&p.busted)mult+=30;
            if(g.Has(24)&&t.hot>0)mult+=10;
            if(g.Has(33)&&(h.flags&16)!=0&&(used&8)==0){add+=150;used|=8;}
            if(g.Has(34)&&h.pairs>=2&&(used&16)==0){add+=150;used|=16;}
            int purple=0;
            for(int bits=m;bits!=0;bits&=bits-1){
                int i=First(bits),u=f[i],id=g.dice[i];
                bool single=u==1||u==5;
                if(u==t.elixir)vials++;
                faces|=1<<(u-1); sum+=u;
                switch(id){
                case 2: if(!single)add+=100;break;
                case 3: case 6:if((id==3&&u==1)||u==5){add+=50;extra++;}break;
                case 4: if((h.clean&(1<<u))!=0)add+=100;break;
                case 5:case 8:add+=u*(u==t.elixir?2:1)*(id==5?10:6);break;
                case 7:case 12:if(n%2==(id==7?1:0))mult+=10;break;
                case 11:case 13:if((h.same&(1<<u))!=0)add+=id==11?75:50;break;
                case 16:case 18:if((h.salt&(1<<u))!=0)add+=id==16?75:50;break;
                case 19:add+=75+(t.blazing?125:0);if(!t.blazing)heat++;break;
                case 20:case 23:if(t.blazing)heal+=u*(id==20?100:75);break;
                case 21:case 24:if(t.blazing)direct+=u*(id==21?25:20);break;
                case 22:case 25:heat+=id==22?2:1;break;
                case 26:add+=p.marks*50;if(u==2)add+=50;break;
                case 29:if(u==2&&p.marks>0)add+=50;break;
                case 31:case 32:if(p.marks>=(id==31?2:3))add+=100;break;
                case 39:if(group&&!run&&h.ones+h.fives==0)heal+=100;break;
                case 40:purple++;break;
                }
                if(u==2&&p.marks>=3&&(p.marks==4||t.taken==0))add+=g.level==1?100:120;
            }
            if(purple>0&&Count(faces)==n)heal+=purple*100;
            if(g.core==3){
                vials=Math.Min(vials,Math.Max(0,(g.level==3?4:3)-t.vials));
                direct+=(vials+extra)*((g.level==1?75:100)+(g.Has(44)?2*p.elixirTriggers:0));
                if(g.Has(32)&&t.chain<2&&t.chain+vials+extra>=2)add+=150;
            }
            if(group&&(rule==40301||rule==40402)&&(used&32)==0){add+=rule==40301?200:100;used|=32;}
            if(run&&rule==40302&&(used&64)==0){add+=200;used|=64;}
            switch(rule){
            case 40101: {
                int singles=h.ones*100+h.fives*50;
                if(g.core==2)singles+=singles/2;
                score=Math.Max(0,score-singles)/2+singles*2;break;
            }
            case 40113:heal+=sum*15;break;
            case 40205:if((m&t.curse)!=0)score=score*3/10;break;
            case 40207:cost=200;break;
            case 40209:if(n==1)cost=300;break;
            case 40210:if(n%2==0)cost=444;break;
            case 40404:if((faces&17)!=0){
                int base15=h.ones*100+h.fives*50;
                if(run||group)base15+=Math.Max(0,score-base15*(g.core==2?3:2)/2);
                score-=base15/5;
            }break;
            case 40406:
                if(group)cost=100;
                // The even bonus shares the straight's base, not its Dance bonus.
                if(phase>=1)add+=h.even/10;
                break;
            }
            if(rule==40105){direct+=heal;heal=0;}
            int gain=free?0:Credit(g,t,score*mult/100+add);
            if(g.core==5&&g.level==3&&n>=5&&(used&128)==0){direct+=gain/5;used|=128;}
            int next=t.points+gain,combined=t.faces|faces;
            int banked=End(g,t,rule,phase,next,combined,left,p.marks);
            int settle=Math.Min(cap,(banked*gainPercent+50)/100);
            direct=Math.Min(direct,cap);
            if(export!=null){
                export[m]=new Move{mask=m,value=gain,direct=direct,heal=heal,cost=cost,elix=vials,settle=banked};
                continue;
            }
            bool locked=rule==40112&&t.hot==0;
            if(locked)settle=Math.Min(settle,Math.Max(0,q.hp-direct-1));
            bool kill=!locked&&direct+settle>=q.hp;
            int hot=left==0?Credit(g,t,Hot(g,rule,next,t.hot)):0;
            int rest=left==0?g.n:left;
            bool canRoll=(left>0||g.maxHot<0||t.hot<g.maxHot)&&t.taken<31;
            double utility=settle;
            bool roll=false;
            double planned=double.NegativeInfinity;
            if(!kill&&canRoll){
                double future=Ev(profile,rest,next+hot)*risk-stopCost;
                if(rule==40204)future-=next*0.15;
                if(rule==40201)future-=500*(rest==1?.63:rest==2?.41:rest==3?.27:.09);
                if(rule==40106&&rest<2)future=0;
                if(rule==40107)future*=.80;
                if(rule==40207)future-=140;
                if(rule==40209&&rest<3)future-=125;
                if(rule==40206&&next<500)future+=80;
                if(locked)future+=left==0?Math.Max(0,next-settle)+350:80;
                if(rule==40304&&rest==1)future+=next*.30;
                if(rule==40410&&left==0)future+=.6*Math.Min(300,p.cap-p.hp);
                if(rule==40412&&phase>=1&&left==0)future+=.6*Math.Min(500,p.cap-p.hp);
                if(rule==40412&&phase>=2&&t.taken==2)future+=200;
                if(g.Has(21))future+=25;
                if(g.Has(20)&&rest==1&&!p.usedShip)future+=175;
                if(g.core==3&&t.vials+vials<3)future+=40;
                if(rule==40203&&round==4&&settle+direct<q.hp)future+=10000;
                if(g.policy>=5){
                    if(left!=0)future+=PoolBonus(g,active^m,next,t.hot,yellow,f,t.elixir);
                    if(left==0)future+=g.policy==9?270:g.policy==6?60:150;
                    if(rule==40106&&left==1)future=-1;
                    if(g.policy==7&&q.hp-settle<=450&&left<=2&&left>0)future-=110;
                    if(g.policy==8&&p.hp<=1450&&!kill&&left>=2)future+=120;
                    if(rule==40412&&phase>=1&&left==0)future+=Math.Min(500,p.cap-p.hp)*.4;
                    if(g.policy==6&&left>0&&left<=2&&next>=400)future-=75;
                    if(g.policy==9&&left>=3)future+=135;
                }
                if(g.tune!=null)future+=Leverage(g,active^m,left,next,t.hot,rule,phase,p.hp,p.cap,q.hp);
                if(player&&g.tune!=null&&g.tune.Length>=30)
                    future+=Situational(g,active^m,left,settle,q.hp,p.hp,p.cap,t.hot,phase,round,cap,next,n);
                future*=gainPercent*.01;
                if(player&&g.book!=null)
                    future=Project(g,active^m,in t,next+hot,direct,vials,settle,q.hp,p.hp,p.cap,
                                   cap,gainPercent,future,phase,n);
                if(player && rule==40412 && g.core==2 && g.tune?.Length==30 &&
                   t.hot==0 && left==3 && GoldAndColours(g,active^m))
                    future+=270;
                planned=future;
                if(future>utility&&settle<cap){roll=true;utility=future;}
            }
            double side=direct+.7*Math.Min(heal,p.cap-p.hp)-cost-.5*(direct>0?reflection:0)-n*.25;
            utility+=side;
            if(player&&g.tune!=null&&g.tune.Length>=30){
                utility+=g.tune[28]*Math.Min(heal,p.cap-p.hp)+g.tune[29]*direct;
            }
            if(g.policy>=5&&g.policy<=9&&g.core==5&&n>=5)utility+=60;
            if(g.policy==8)utility+=Math.Min(heal,p.cap-p.hp)*.4;
            // Reaching the damage ceiling on this turn is as good as a
            // guaranteed kill for the current quarter of the health bar.
            if(player&&rule==40114&&g.tune!=null&&g.tune.Length>=30&&settle==cap)
                utility=990000+Math.Min(heal,p.cap-p.hp)-n*.25;
            if(player&&rule==40117&&!kill&&canRoll&&g.map!=null&&g.tune?.Length is 49 or 50)
                utility=RaceChoice(g,active^m,t.hot,next,p.hp,q.hp,n,out roll,g.tune.Length==50?fineRace.Value:null);
            else if(player&&!kill&&canRoll&&g.tune?.Length==50){
                if(OfflinePolicy==null)throw new InvalidOperationException("missing offline endgame");
                utility=OfflinePolicy(g,rule,active^m,in t,next,p.hp,q.hp,round,q.stage,heal,n,vials,direct,cost,out roll);
            }
            if(kill)utility=1000000-n*2-cost+Math.Min(heal,p.cap-p.hp);
            // Only a full refill of >=5 resonance dice is unconditionally safe.
            // On the penultimate bar this can heal before handing over the turn.
            if(player&&g.tune!=null&&g.tune.Length>=13&&g.tune[12]>0&&rule==40412&&phase==1&&
                g.core==4&&g.n>=5&&p.hp<p.cap-100&&t.hot<3&&q.hp>direct){
                bool assured=left==0;
                if(!assured&&left==2&&t.hot==0){
                    for(int bits=active^m;bits!=0;bits&=bits-1)if(g.dice[First(bits)]==9)assured=true;
                }
                if(kill&&assured&&canRoll){roll=true;utility=1010000+Math.Min(heal,p.cap-p.hp)+(left==0?500:0);}
                if(roll&&assured&&!kill)utility+=g.tune[12]*Math.Min(500,p.cap-p.hp);
            }
            bool fatal=p.hp+heal<=cost+(direct>0?reflection:0);
            if(fatal&&!kill)utility-=2000000;
            // Retain the best legal action of each kind on this same roll.
            bool consider=adaptive && !kill && !fatal;
            bool keep=consider && (rule!=40206 || next>=500) && settle+side>bank.util;
            bool retry=consider && canRoll && (rule!=40106 || left!=1) && planned+side>push.util;
            // On the last revival turn, a smaller hit can leave less HP
            // than a knockout. Include direct damage from the selected dice.
            bool spare=lastRevive && !kill && !fatal && q.hp-direct-settle<=q.cap/2-150
                       && settle+side>hold.util;
            if(utility<=best.util && !keep && !retry && !spare)continue;
            var candidate=new Move{mask=m,kept=n,value=gain,settle=settle,direct=direct,
                heal=heal,cost=cost,energy=heat,elix=vials,parity=combined,traits=vials+extra,
                spent=used,reroll=roll,wild=wild,util=utility};
            if(utility>best.util)best=candidate;
            if(spare){hold=candidate;hold.reroll=false;hold.util=settle+side;}
            if(keep){bank=candidate;bank.reroll=false;bank.util=settle+side;}
            if(retry){push=candidate;push.reroll=true;push.util=planned+side;}
        }
        if(hold.mask!=0 && (best.direct+best.settle>=q.hp || q.hp-hold.direct-hold.settle<=600))
            return hold;
        return adaptive?Adapt(p,q,t,rule,round,active,f,yellow,best,bank,push,cut.Value,bars):best;
    }
}
}
