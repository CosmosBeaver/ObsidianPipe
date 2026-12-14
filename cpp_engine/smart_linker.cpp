#include <iostream>
#include <vector>
#include <string>
#include <queue>
#include <unordered_map>
#include <algorithm>
#include <mutex>
#include <cctype>

using namespace std;

// Structure for a node from the Trie
// IMPORTANT : "children" is a way to "choose" on which path the you would go on from the current node
// since one node (e.g. root) can have multiple links, each leading us to a different node from the lower layer
struct TrieNode {
    unordered_map<char, int> children; // Saves the childrens's index and the letter you need to ACCESS IT.
    int fail = 0; // Failure link
    vector<int> output; // Words' IDs end here
};

// Case-folds UTF-8 text WITHOUT changing its length, so byte offsets in the folded copy
// are valid in the original: ASCII A-Z, Latin-1 uppercase (Â, Î, ...), Ă, Ș, Ț, and the
// legacy cedilla forms ş/Ş/ţ/Ţ (which become the correct comma-below ș/ț).
static string fold(const string& s){
  string r = s;
  for(size_t i = 0; i < r.size(); ++i){
    unsigned char b = r[i];
    if(b >= 'A' && b <= 'Z'){ r[i] = char(b + 32); continue; }
    if(i + 1 >= r.size()) break;
    unsigned char c = r[i + 1];
    if(b == 0xC3 && c >= 0x80 && c <= 0x9E && c != 0x97){ r[i + 1] = char(c + 0x20); ++i; }   // À-Þ -> à-þ
    else if(b == 0xC4 && c == 0x82){ r[i + 1] = char(0x83); ++i; }                              // Ă -> ă
    else if(b == 0xC8 && (c == 0x98 || c == 0x9A)){ r[i + 1] = char(c + 1); ++i; }              // Ș Ț -> ș ț
    else if(b == 0xC5 && (c == 0x9E || c == 0x9F)){ r[i] = char(0xC8); r[i + 1] = char(0x99); ++i; } // Ş ş -> ș
    else if(b == 0xC5 && (c == 0xA2 || c == 0xA3)){ r[i] = char(0xC8); r[i + 1] = char(0x9B); ++i; } // Ţ ţ -> ț
  }
  return r;
}

// Letters, digits, '_' and any non-ASCII byte (Romanian letters are multi-byte) count as part of a word.
static bool is_word_byte(unsigned char b){
  return (b >= '0' && b <= '9') || (b >= 'a' && b <= 'z') || (b >= 'A' && b <= 'Z') || b == '_' || b >= 0x80;
}

// Marks bytes that must never be linked: YAML front matter, the note's "# Title" line,
// fenced and inline code, $$math$$ and $math$, [[links]] / ![[embeds]], [text](url) / ![](img), and bare URLs.
static vector<bool> protected_mask(const string& t){
  const size_t n = t.size(), npos = string::npos;
  vector<bool> p(n, false);
  auto mark = [&](size_t a, size_t b){ for(size_t k = a; k < b && k < n; ++k) p[k] = true; };
  auto line_end = [&](size_t from){ size_t e = t.find('\n', from); return e == npos ? n : e; };

  size_t i = 0;
  if(t.compare(0, 4, "---\n") == 0 || t.compare(0, 5, "---\r\n") == 0){
    size_t e = t.find("\n---", 3);
    i = e == npos ? n : line_end(e + 4);
    mark(0, i);
  }
  if(i < n && t[i] == '\n') ++i;
  if(t.compare(i, 2, "# ") == 0){ size_t e = line_end(i); mark(i, e); i = e; }

  bool line_start = (i == 0 || t[i - 1] == '\n');
  while(i < n){
    char c = t[i];
    if(c == '\n'){ line_start = true; ++i; continue; }
    if(line_start && (t.compare(i, 3, "```") == 0 || t.compare(i, 3, "~~~") == 0)){
      size_t e = t.find("\n" + t.substr(i, 3), i + 3);
      size_t end = e == npos ? n : line_end(e + 4);
      mark(i, end); i = end; continue;
    }
    line_start = false;
    size_t nl = line_end(i);
    if(c == '`'){
      size_t e = t.find('`', i + 1);
      if(e != npos && e < nl){ mark(i, e + 1); i = e + 1; continue; }
    } else if(c == '$'){
      if(t.compare(i, 2, "$$") == 0){
        size_t e = t.find("$$", i + 2);
        size_t end = e == npos ? n : e + 2;
        mark(i, end); i = end; continue;
      }
      size_t e = t.find('$', i + 1);
      if(e != npos && e > i + 1 && e < nl){ mark(i, e + 1); i = e + 1; continue; }
    } else if(c == '['){
      size_t start = (i > 0 && t[i - 1] == '!') ? i - 1 : i;
      if(t.compare(i, 2, "[[") == 0){
        size_t e = t.find("]]", i + 2);
        if(e != npos){ mark(start, e + 2); i = e + 2; continue; }
      } else {
        size_t e = t.find(']', i + 1);
        if(e != npos && e < nl && e + 1 < n && t[e + 1] == '('){
          size_t close = t.find(')', e + 2);
          if(close != npos && close < nl){ mark(start, close + 1); i = close + 1; continue; }
        }
      }
    } else if(c == 'h' && (t.compare(i, 7, "http://") == 0 || t.compare(i, 8, "https://") == 0)){
      size_t e = i;
      while(e < n && !isspace((unsigned char)t[e])) ++e;
      mark(i, e); i = e; continue;
    }
    ++i;
  }
  return p;
}

class SmartLinker {
  private:
    vector<TrieNode> trie;
    vector<string> keywords;

    // Building the failure links using BFS
    void build_failure_links(){
      queue<int> q;
      for(auto& pair : trie[0].children){
        trie[pair.second].fail = 0;
        q.push(pair.second);
      }

      while(!q.empty()){
        int current = q.front();
        q.pop();

        for(auto& pair : trie[current].children){
          char c = pair.first;
          int child = pair.second;

          int fail_node = trie[current].fail;
          while(fail_node > 0 && !trie[fail_node].children.count(c)){
            fail_node = trie[fail_node].fail;
          }
          if(trie[fail_node].children.count(c)){
            trie[child].fail = trie[fail_node].children[c];
          }else {
            trie[child].fail = 0;
          }

          // Sticking the outputs of the current node
          auto& fail_out = trie[trie[child].fail].output;
          trie[child].output.insert(trie[child].output.end(), fail_out.begin(), fail_out.end());

          q.push(child);
        }
      }
    }

  public:
    SmartLinker(){
      trie.emplace_back(); // Root node (index 0)
    }

    // 1) Initialize tree with all words from master_glossary
    void initialize_search_tree(const vector<string>& words){
      keywords.clear();
      trie.clear();
      trie.emplace_back();

      // Building the Trie on folded keywords (case-insensitive, cedilla == comma-below)
      for(const string& word : words){
        if(word.empty()) continue;
        int node = 0;
        for(char c : fold(word)){
          if(!trie[node].children.count(c)){
            trie[node].children[c] = trie.size();
            trie.emplace_back();
          }
          node = trie[node].children[c];
        }
        trie[node].output.push_back((int)keywords.size());
        keywords.push_back(word);
      }
      build_failure_links();
    }

    // 2) Searches the text and replaces whole-word matches with [[Word]] (or [[Word|as written]])
    string inject_obsidian_links(const string& text){
      if (keywords.empty() || text.empty()) return text;

      const string folded = fold(text);
      const vector<bool> prot = protected_mask(text);
      int node = 0;
      // Keeps the found intervals: [start_index, length, word_id]
      struct Match { size_t start, len; int word; };
      vector<Match> matches;

      for(size_t i = 0; i < folded.size(); ++i){
        char c = folded[i];
        while(node > 0 && !trie[node].children.count(c)){
          node = trie[node].fail;
        }
        if (trie[node].children.count(c)){
          node = trie[node].children[c];
        }

        for(int word_idx : trie[node].output){
          const string& kw = keywords[word_idx];
          size_t len = kw.size();
          size_t start = i + 1 - len;
          // Whole words only: no "prob[[lema]]"
          if(is_word_byte(kw.front()) && start > 0 && is_word_byte(text[start - 1])) continue;
          if(is_word_byte(kw.back()) && i + 1 < text.size() && is_word_byte(text[i + 1])) continue;
          bool blocked = false;
          for(size_t k = start; k <= i && !blocked; ++k) blocked = prot[k];
          if(blocked) continue;
          matches.push_back({start, len, word_idx});
        }
      }

      // Leftmost first; at the same start the longest keyword wins ("Teorema lui Pitagora" over "Teorema")
      sort(matches.begin(), matches.end(), [](const Match& a, const Match& b){
        return a.start != b.start ? a.start < b.start : a.len > b.len;
      });

      string result;
      size_t last_pos = 0;
      for(const Match& m : matches){
        if(m.start < last_pos) continue;  // overlaps a link already made

        const string& kw = keywords[m.word];
        string written = text.substr(m.start, m.len);
        result += text.substr(last_pos, m.start - last_pos);
        result += written == kw ? "[[" + kw + "]]" : "[[" + kw + "|" + written + "]]";
        last_pos = m.start + m.len;
      }
      result += text.substr(last_pos);
      return result;
    }
};

// Global initialization
SmartLinker global_linker;
// The bindings release the GIL, so two Python threads could call in at once
std::mutex linker_mutex;

void init_tree(const vector<string>& words){
  std::lock_guard<std::mutex> lock(linker_mutex);
  global_linker.initialize_search_tree(words);
}

string inject_links(const string& text){
  std::lock_guard<std::mutex> lock(linker_mutex);
  return global_linker.inject_obsidian_links(text);
}
