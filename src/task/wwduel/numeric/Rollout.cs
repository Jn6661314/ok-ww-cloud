using System;
namespace DuelLab {
public static partial class Lab {
    // 0 nominal, 1 stronger decision making, 2 alternate hidden loadout/phase interpretation.
    static bool Legendary(int id)=>id==2||id==9||id==14||id==19||id==26;
    static int PickNormal(Gear gear,ref RandomStream rng) {
        int i;
        do{i=rng.Draw(gear.n);}while(Legendary(gear.dice[i]));
        return i;
    }
    static Gear Expand(Gear g,int len){
        int[] d=new int[len];Array.Fill(d,1);
        Array.Copy(g.dice,d,Math.Min(len,g.n));
        return new Gear(g.core,g.level,d,Array.Empty<int>(),g.policy,g.maxHot){items=g.items,tune=g.tune};
    }
    static void Redistribute(ref Gear first,ref Gear second,int rule,ref RandomStream rng){
        first=Expand(first,first.n);second=Expand(second,second.n);
        if(rule==40118){
            int i=PickNormal(first,ref rng),j=PickNormal(second,ref rng);
            (first.dice[i],second.dice[j])=(second.dice[j],first.dice[i]);return;
        }
        Span<int> pile=stackalloc int[16];int n=0;
        foreach(int d in first.dice)if(!Legendary(d))pile[n++]=d;
        foreach(int d in second.dice)if(!Legendary(d))pile[n++]=d;
        for(int i=n-1;i>0;i--){int k=rng.Draw(i+1);(pile[i],pile[k])=(pile[k],pile[i]);}
        for(int i=0;i<first.n;i++)if(!Legendary(first.dice[i]))first.dice[i]=pile[--n];
        for(int i=0;i<second.n;i++)if(!Legendary(second.dice[i]))second.dice[i]=pile[--n];
    }
    static int Relative(int rule,bool player) {
        if(player)return rule;
        switch(rule){
        case 40109:case 40110:case 40111:case 40112:case 40114:case 40115:case 40116:case 40117:
        case 40203:case 40205:case 40206:case 40307:return 0;
        default:return rule;
        }
    }
    static void Hit(ref Fighter p,ref Fighter q,int dmg,int rule,int phase,bool locked=false){
        if(dmg<=0)return;
        if(q.gear.Has(47)&&q.round<=2)dmg=dmg*4/5;
        q.hp-=rule==40114?Math.Min(q.cap/4,dmg):dmg;
        if(locked&&q.hp<1)q.hp=1;
        p.hp-=Reflect(rule,phase);
    }
    static void Recover(ref Fighter p,ref Fighter q,int amount,int rule){
        if(rule==40105){q.hp-=amount;return;}
        p.hp=Math.Min(p.cap,p.hp+amount);
        if(rule==40116)q.hp=Math.Min(q.cap,q.hp+amount);
    }
    static void Act(ref Fighter p,ref Fighter q,int rule,int phase,int round,bool player,
                    ref RandomStream rng,Result res,int scenario,double? cut=null,int bars=0){
        Gear original=p.gear,g=original;
        if(player)res.turns++;else res.enemyTurns++;
        var t=new Turn{points=p.bonus+(g.Has(30)?50:0)};
        p.bonus=0;
        if(g.core==3){int pip=rng.Draw(4);t.elixir=pip==3?6:2+pip;}
        if(rule==40205)t.curse=1<<PickNormal(g,ref rng);
        int profile=Profile(g,t.elixir),active=(1<<g.n)-1,yellow=0;
        Span<int> f=stackalloc int[8];f.Clear();
        bool bust=false;
        for(int num=1;num<=40;num++){
            if(player)res.rolls++;else res.enemyRolls++;
            if(q.gear.core==6)q.heat2++;
            int sum=Draw(g,f,active,ref t,ref p,rule,ref rng,ref yellow);
            if(p.hp<=0)break;
            if(g.core==6){
                p.heat2+=2;
                t.blazing=p.heat2>=(g.level==3?14:16);
                if(t.blazing)t.points+=Credit(g,t,sum*(g.level==1?15:20)+(g.Has(31)&&num>1?75:0));
            }
            if(g.Has(20)&&Count(active)==1&&!p.usedShip){t.points+=Credit(g,t,450);p.usedShip=true;}
            if(g.Has(21))t.points+=Credit(g,t,30);
            if(rule==40412&&phase>=2&&num==4)t.points+=Credit(g,t,300);
            Move mv=Choose(p,q,f,active,t,rule,phase,round,profile,player,yellow,cut:cut,bars:bars);
            if(res.trace!=null){
                var dice=new System.Text.StringBuilder();
                for(int d=0;d<g.n;d++)if((active&(1<<d))!=0){
                    if((mv.mask&(1<<d))!=0)dice.Append('[');
                    dice.Append(f[d]);
                    if((mv.mask&(1<<d))!=0)dice.Append(']');
                    dice.Append(' ');
                }
                string action=mv.mask==0?"无可选组合":mv.reroll?(active==mv.mask?"连击":"重投"):"结算";
                string detail=mv.mask==0?"":$" 计分+{mv.value} 直伤{mv.direct} 治疗{mv.heal} 自损{mv.cost} 结算预估{mv.settle}";
                string potion=t.elixir==0?"":$"灵药{t.elixir} ";
                res.trace.Add($"第{round}回合 阶段{phase+1} {(player?"我方":"对方")} HP{p.hp}/{q.hp} {potion}第{num}掷 {dice}{action}{detail}");
            }
            if(mv.mask==0){
                if(!t.freeBust&&((rule==40111&&round%2==0)||(g.core==8&&phase>=2))){
                    t.freeBust=true;continue;
                }
                bust=true;
                if(player)res.busts++;
                if(rule==40201||(rule==40111&&round%2==1))p.hp-=500;
                if(g.Has(18))Hit(ref p,ref q,t.points*15/100,rule,phase,rule==40112&&t.hot==0);
                break;
            }
            if(player)res.selected+=mv.kept;
            t.taken++;
            t.used=mv.spent;t.points+=mv.value;t.star|=mv.wild;t.vials+=mv.elix;
            p.elixirTriggers+=mv.traits;t.faces=mv.parity;t.chain+=mv.traits;
            p.heat2+=mv.energy*2;
            if(mv.cost>0)Hit(ref q,ref p,mv.cost,rule,phase);
            if(p.hp<=0)break;
            if(mv.heal>0)Recover(ref p,ref q,mv.heal,rule);
            bool locked=rule==40112&&t.hot==0;
            Hit(ref p,ref q,mv.direct,rule,phase,locked);
            if(g.core==7&&p.marks<4){
                // Exact random task sequence isn't published. Vary task difficulty with scenario.
                bool task=scenario==1?t.taken>=1:scenario==2?t.taken>=3:t.taken>=2||mv.kept>=4;
                if(task&&(t.used&256)==0){
                    t.used|=256;p.marks++;
                    if(p.marks==1)p.bonus=g.level==1?150:180;
                    if(p.marks==2)Hit(ref p,ref q,g.level==1?300:360,rule,phase,locked);
                    if(p.marks==3)Recover(ref p,ref q,g.level==1?650:780,rule);
                    if(g.Has(35))Hit(ref p,ref q,150,rule,phase,locked);
                }
            }
            if(q.hp<=0||p.hp<=0)break;
            if(!mv.reroll){
                if(player)res.settlements++;
                Hit(ref p,ref q,mv.settle,rule,phase,locked);
                if(rule==40306&&t.taken>=3)Recover(ref p,ref q,mv.settle*3/10,rule);
                break;
            }
            if(rule==40204&&rng.Draw(10)<3)t.points/=2;
            if(active==mv.mask){
                if(rule==40307&&Count(active)==1&&g.n<8)p.gear=g=Expand(g,g.n+1);
                t.points+=Credit(g,t,Hot(g,rule,t.points,t.hot));
                t.hot++;if(player)res.hot++;
                if(rule==40410)Recover(ref p,ref q,300,rule);
                if(rule==40412&&phase>=1)Recover(ref p,ref q,500,rule);
                if(g.core==8&&phase>=1){yellow=0;t.star=false;}
                active=(1<<g.n)-1;
            }else active^=mv.mask;
        }
        if(rule==40102)p.hp-=p.cap/10;
        if(g.core==6&&g.Has(46)&&t.blazing)Hit(ref p,ref q,100,rule,phase);
        if(g.core==6)p.heat2=t.blazing?0:bust?p.heat2/2:p.heat2;
        p.busted=bust;p.gear=original;
    }
    static Result Run(Job j){
        Result res=new Result();
        if(j.collect)res.outcomes=new byte[j.samples];
        // Ten little-endian counters per attempt. No input or timers are used.
        if(j.timing)res.events=new byte[checked(j.samples*20)];
        if(j.trace){
            if(j.samples!=1)throw new ArgumentException("trace requires one sample");
            res.trace=new System.Collections.Generic.List<string>();
        }
        int rule=j.forceRule<0?j.weather:j.forceRule;
        Gear proto=rule==40117?new Gear(1,1,j.dice,Array.Empty<int>(),j.policy,-1):
                               new Gear(j.core,j.level,j.dice,j.items,j.policy,-1);
        proto.tune=j.tune;
        Prepare(proto,rule);
        Gear[] opp=new Gear[3];
        for(int k=0;k<3;k++){
            opp[k]=Opponent(j,k,0);
            if(rule==40305)opp[k]=Expand(opp[k],opp[k].n+1);
        }
        if(rule==40305)proto=Expand(proto,proto.n+1);
        for(int sample=j.offset;sample<j.offset+j.samples;sample++){
            int sc=j.scenario==-1?sample%3:j.scenario;
            ulong basis=unchecked((ulong)(uint)j.seed*0x517cc1b727220a95UL+
                 (ulong)j.id*0x9e3779b97f4a7c15UL+(ulong)sample*0xbf58476d1ce4e5b9UL);
            Gear me=proto,enemy=opp[sc];
            var rng=new RandomStream(basis);
            if(rule==40104||rule==40118)Redistribute(ref me,ref enemy,rule,ref rng);
            var p=new Fighter(me,j.health);var q=new Fighter(enemy,j.hp[0]);
            int r0=res.rolls, e0=res.enemyRolls,s0=res.selected,turn0=res.turns;
            int enemy0=res.enemyTurns,hot0=res.hot,bust0=res.busts,settle0=res.settlements;
            bool win=false;
            int round;
            for(round=1;round<=50;round++){
                p.round=q.round=round;
                int phase=sc==2&&j.hp.Length>1?j.hp.Length-1:q.stage;
                rng=new RandomStream(basis+(ulong)(2*round)*0x94d049bb133111ebUL);
                Act(ref p,ref q,rule,phase,round,true,ref rng,res,sc,j.cut,j.hp.Length);
                if(p.hp<=0||rule==40115&&p.hp*5<p.cap)break;
                if(q.hp<=0){
                    if(rule==40109&&round<=3&&(!q.revived||sc==1)){
                        q.revived=true;q.hp=q.cap/2;
                    }else if(q.stage+1<j.hp.Length){
                        q.stage++;q.cap=q.hp=j.hp[q.stage];
                        if(sc!=2)phase=q.stage;
                    }else{win=true;break;}
                }
                rng=new RandomStream(basis+(ulong)(2*round+1)*0x94d049bb133111ebUL);
                Act(ref q,ref p,Relative(rule,false),phase,round,false,ref rng,res,sc);
                if(p.hp<=0||rule==40115&&p.hp*5<p.cap)break;
                if(q.hp<=0){
                    if(q.stage+1==j.hp.Length){win=true;break;}
                    q.stage++;q.cap=q.hp=j.hp[q.stage];
                }
                if(rule==40203&&round>=4)break;
                if(rule==40410&&phase>=1){
                    Recover(ref p,ref q,p.cap/20,rule);Recover(ref q,ref p,q.cap/20,rule);
                }
            }
            if(res.trace!=null)res.trace.Add($"{(win?"胜利":"未胜")} 我方剩余{Math.Max(0,p.hp)} 对手第{q.stage+1}阶段剩余{Math.Max(0,q.hp)}");
            int dt=res.turns-turn0;
            // Decisecond proxy for comparisons, not measured game wall clock.
            long ticks=90L+dt*24L+23L*(res.rolls-r0)+8L*(res.enemyRolls-e0)+7L*(res.selected-s0);
            res.ticks+=ticks;
            if(win){
                if(j.collect)res.outcomes[sample-j.offset]=1;
                res.wins++;res.scenarioWins[sc]++;res.winningTicks+=ticks;
                if(dt==1)res.oneTurn++;
            }else{res.losingTicks+=ticks;if(round>50)res.draws++;}
            if(j.timing){
                int offset=(sample-j.offset)*20;
                void Record(int x){
                    System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(
                        res.events.AsSpan(offset,2),checked((ushort)x));
                    offset+=2;
                }
                Record(win?1:0);Record(dt);Record(res.rolls-r0);Record(res.selected-s0);
                Record(res.enemyTurns-enemy0);Record(res.enemyRolls-e0);Record(res.hot-hot0);
                Record(res.busts-bust0);Record(res.settlements-settle0);Record(q.stage);
            }
            res.lastLives+=q.stage;
        }
        return res;
    }
}
}
