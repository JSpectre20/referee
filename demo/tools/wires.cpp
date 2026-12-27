// SPDX-License-Identifier: Apache-2.0
// Draws every routed signal wire of the hardened chip as light: the page's picture of the die.
//   g++ -O2 demo/tools/wires.cpp -o wires && ./wires PLACED_AND_ROUTED.def 2 > die.pgm    (2 pixels per micron)
// Input: the routed DEF of the hardening run (NETS section). Each pixel gets the length of wire crossing it.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
int main(int argc, char** argv) {
  std::ifstream f(argv[1]);
  const double s = atof(argv[2]);
  std::string line, tok;
  double dw = 0, dh = 0;
  int W = 0, H = 0;
  std::vector<float> img;
  bool nets = false;
  long segs = 0;
  double total = 0;
  while (std::getline(f, line)) {
    if (!line.compare(0, 7, "DIEAREA")) {
      double a, b;
      sscanf(line.c_str(), "DIEAREA ( %lf %lf ) ( %lf %lf )", &a, &b, &dw, &dh);
      W = std::ceil(dw / 1000 * s); H = std::ceil(dh / 1000 * s);
      img.assign((size_t)W * H, 0);
    }
    if (!line.compare(0, 5, "NETS ")) nets = true;
    if (!line.compare(0, 8, "END NETS")) nets = false;
    if (!nets || (line.find("ROUTED ") == std::string::npos && line.find(" NEW ") == std::string::npos)) continue;
    // ( x y [ext] ) ( x|* y|* [ext] )
    std::vector<double> xs, ys;
    size_t p = 0;
    if (size_t r = line.find("RECT"); r != std::string::npos) line.resize(r);  // (a patch of metal, given relative to its via)
    while ((p = line.find('(', p)) != std::string::npos) {
      std::istringstream is(line.substr(p + 1, 64));
      std::string a, b;
      is >> a >> b;
      double x = a == "*" ? (xs.empty() ? 0 : xs.back()) : atof(a.c_str()), y = b == "*" ? (ys.empty() ? 0 : ys.back()) : atof(b.c_str());
      xs.push_back(x); ys.push_back(y);
      p++;
    }
    for (size_t i = 1; i < xs.size() && i < 2; i++) {
      double x0 = xs[i - 1] / 1000 * s, y0 = ys[i - 1] / 1000 * s, x1 = xs[i] / 1000 * s, y1 = ys[i] / 1000 * s;
      if (x0 > x1) std::swap(x0, x1);
      if (y0 > y1) std::swap(y0, y1);
      segs++; total += (x1 - x0 + y1 - y0) / s;
      if (x1 - x0 > y1 - y0) {
        int y = std::min(H - 1, (int)y0);
        for (int x = x0; x <= (int)x1 && x < W; x++) img[(size_t)(H - 1 - y) * W + x] += std::min(x + 1.0, x1) - std::max((double)x, x0);
      } else {
        int x = std::min(W - 1, (int)x0);
        for (int y = y0; y <= (int)y1 && y < H; y++) img[(size_t)(H - 1 - y) * W + x] += std::min(y + 1.0, y1) - std::max((double)y, y0);
      }
    }
  }
  std::vector<float> v(img);
  std::nth_element(v.begin(), v.begin() + v.size() * 995 / 1000, v.end());
  float top = v[v.size() * 995 / 1000];
  fprintf(stderr, "%ld segments, %.2f m of wire, %dx%d, white = %.2f\n", segs, total / 1e6, W, H, top);
  printf("P5\n%d %d\n255\n", W, H);
  for (float a : img) putchar((int)std::min(255.0, 255 * std::pow(a / top, 0.75)));
}
