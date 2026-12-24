#pragma once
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
} // namespace workbox::prototype
