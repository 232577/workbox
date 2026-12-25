#pragma once
#include <algorithm>
#include <array>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace workbox::prototype {
// Comparison only: literal, one positive download counter, then a known
// document label. Never remove a project version or arbitrary annotation.
inline std::optional<std::vector<std::string>> orderedManualWordTiers(std::string_view original){
    using namespace std::literals;
    if(original.empty()||original.size()>4096||original.find_first_of("/\\\r\n")!=original.npos||
       original.find('\0')!=original.npos)return std::nullopt;
    std::vector<std::string> tiers{std::string(original)};
    auto stem=original;
    for(const auto& [open,close]:std::array{std::pair{"("sv,")"sv},std::pair{"（"sv,"）"sv}}){
        if(!stem.ends_with(close))continue;
        const auto start=stem.rfind(open);
        if(start==stem.npos||!start)break;
        auto digits=stem.substr(start+open.size(),stem.size()-start-open.size()-close.size());
        unsigned count=0;bool valid=true;
        while(!digits.empty()){
            int value=-1;std::size_t width=0;
            const auto c=static_cast<unsigned char>(digits.front());
            if(c>='0'&&c<='9'){value=c-'0';width=1;}
            else if(digits.size()>=3&&digits.starts_with("\xef\xbc")){
                const auto tail=static_cast<unsigned char>(digits[2]);
                if(tail>=0x90&&tail<=0x99){value=tail-0x90;width=3;}
            }
            if(value<0||(!count&&value==0)||++count>8){valid=false;break;}
            digits.remove_prefix(width);
        }
        if(valid&&count){
            auto shorter=stem.substr(0,start);
            while(!shorter.empty()){
                if(shorter.ends_with(" "))shorter.remove_suffix(1);
                else if(shorter.ends_with("　"))shorter.remove_suffix(std::string_view("　").size());
                else break;
            }
            if(shorter.empty())return std::nullopt;
            tiers.emplace_back(shorter);stem=shorter;
        }
        break;
    }
    const auto separator=[](char c){return c==' '||c=='_'||c=='.'||c=='-';};
    auto labelStem=stem;
    for(auto note:std::array{"重新下载"sv,"下载说明"sv,"下载链接"sv}){
        if(!labelStem.ends_with(note))continue;
        labelStem.remove_suffix(note.size());
        while(!labelStem.empty()&&separator(labelStem.back()))labelStem.remove_suffix(1);
        break;
    }
    for(auto label:std::array{"操作手册"sv,"用户手册"sv,"申请书"sv,"申请表"sv}){
        if(!labelStem.ends_with(label))continue;
        auto base=labelStem.substr(0,labelStem.size()-label.size());
        if(base.empty()||!separator(base.back()))return std::nullopt;
        while(!base.empty()&&separator(base.back()))base.remove_suffix(1);
        if(base.empty())return std::nullopt;
        tiers.emplace_back(base);return tiers;
    }
    return std::nullopt;
}
// Explicit open underscore annotation: review the complete literal (and one
// unambiguous positive download counter spelling) before progressively shorter
// actual full title candidates. We never normalize to another title, remove
// versions, join words, or use substring/contains matching. The storage reader
// independently proves exact registered names and stops at denied history.
inline std::optional<std::vector<std::string>> orderedOpenWordAnnotationTiers(std::string_view original) {
    using namespace std::literals;
    if(original.empty()||original.size()>4096||original.find_first_of("/\\\r\n\t")!=original.npos||
       original.find('\0')!=original.npos)return std::nullopt;
    const auto content=[](std::string_view x) {
        while(!x.empty()){
            if(x.starts_with(" "sv)||x.starts_with("_"sv))x.remove_prefix(1);
            else if(x.starts_with("　"sv)||x.starts_with("＿"sv))x.remove_prefix(3);
            else return true;
        }
        return false;
    };
    const auto takeDigit=[](std::string_view& x) {
        if(x.empty())return -1;
        const auto c=static_cast<unsigned char>(x.front());
        if(c>='0'&&c<='9'){x.remove_prefix(1);return static_cast<int>(c-'0');}
        if(x.size()>=3&&x.starts_with("\xef\xbc"sv)){
            const auto tail=static_cast<unsigned char>(x[2]);
            if(tail>=0x90&&tail<=0x99){x.remove_prefix(3);return static_cast<int>(tail-0x90);}
        }
        return -1;
    };
    std::vector<std::string> tiers{std::string(original)};
    const auto add=[&](std::string_view x) {
        if(std::find(tiers.begin(),tiers.end(),x)!=tiers.end())return true;
        if(tiers.size()==16)return false; // exhaust complete bounded evidence, never use a partial prefix list
        tiers.emplace_back(x);return true;
    };
    // Match the supported former download-copy spelling before annotations,
    // so a denied exact longer title at either spelling cannot be bypassed.
    const bool fullClose=original.ends_with("）"sv);
    if(fullClose||original.ends_with(")"sv)){
        const auto a=original.rfind("("sv),b=original.rfind("（"sv);
        if(a!=original.npos||b!=original.npos){
            const bool fullOpen=b!=original.npos&&(a==original.npos||b>a);
            const auto start=fullOpen?b:a;
            const auto width=fullOpen?3u:1u,close=fullClose?3u:1u;
            const auto after=start+width;
            if(after<=original.size()-close){
                auto digits=original.substr(after,original.size()-close-after);
                unsigned n=0;int first=-1;bool all=!digits.empty();
                while(!digits.empty()){
                    const auto v=takeDigit(digits);
                    if(v<0){all=false;break;}
                    if(++n==1)first=v;
                }
                if(all){
                    if(!start||fullOpen!=fullClose||first<=0||n>8)return std::nullopt;
                    auto shorter=original.substr(0,start);
                    while(shorter.ends_with(" "sv)||shorter.ends_with("　"sv))
                        shorter.remove_suffix(shorter.ends_with(" "sv)?1:3);
                    if(!content(shorter)||!add(shorter))return std::nullopt;
                }
            }
        }
    }
    const auto initial=tiers.size();
    std::vector<std::pair<std::size_t,std::size_t>> separators;
    for(std::size_t i=0;i<original.size();++i){
        if(original[i]=='_')separators.emplace_back(i,1);
        else if(original.substr(i).starts_with("＿"sv)){separators.emplace_back(i,3);i+=2;}
    }
    for(auto i=separators.rbegin();i!=separators.rend();++i){
        const auto [pos,width]=*i;
        const auto prefix=original.substr(0,pos),suffix=original.substr(pos+width);
        if(!content(prefix)||!content(suffix))continue;
        if(!add(prefix))return std::nullopt;
    }
    if(tiers.size()==initial)return std::nullopt;
    return tiers;
}
// Only after a prefix is proved to be a registered title: an immediately
// following explicit version-shaped token must not be dropped. A later token
// inside a genuine annotation is not a project identity. This prevents both
// unregistered V9.0 -> base and a longer registered version boundary -> shorter.
inline bool openWordAnnotationVersionConflict(std::string_view original,std::string_view title) {
    using namespace std::literals;
    if(!original.starts_with(title))return true;
    auto x=original.substr(title.size());
    if(x.starts_with("_"sv))x.remove_prefix(1);
    else if(x.starts_with("＿"sv))x.remove_prefix(3);
    else return false;
    while(x.starts_with(" "sv)||x.starts_with("　"sv))x.remove_prefix(x.starts_with(" "sv)?1:3);
    if(x.starts_with("V"sv)||x.starts_with("v"sv))x.remove_prefix(1);
    else if(x.starts_with("Ｖ"sv)||x.starts_with("ｖ"sv))x.remove_prefix(3);
    const auto digit=[](std::string_view& v){
        if(v.empty())return false;
        const auto c=static_cast<unsigned char>(v.front());
        if(c>='0'&&c<='9'){v.remove_prefix(1);return true;}
        if(v.size()>=3&&v.starts_with("\xef\xbc"sv)){
            const auto tail=static_cast<unsigned char>(v[2]);
            if(tail>=0x90&&tail<=0x99){v.remove_prefix(3);return true;}
        }
        return false;
    };
    if(!digit(x))return false;
    while(digit(x)){}
    if(x.starts_with("."sv))x.remove_prefix(1);
    else if(x.starts_with("．"sv))x.remove_prefix(3);
    else return false;
    return digit(x);
}
} // namespace workbox::prototype
